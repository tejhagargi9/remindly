"""Storing, finding and revoking Slack installs and member tokens."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from remindly_core.crypto import TokenCipher, TokenCipherError, generate_key
from remindly_core.models import Install, InstallStatus, Platform, UserToken, Workspace
from remindly_core.slack_installs import (
    SlackInstallation,
    SlackInstallError,
    find_install,
    find_user_token,
    revoke_all_user_tokens,
    revoke_install,
    revoke_user_tokens,
    save_installation,
    workspace_external_id,
)
from remindly_core.slack_links import USER_SCOPES
from remindly_core.workspaces import get_workspace, remove_workspace

pytestmark = pytest.mark.integration


@pytest.fixture
def cipher() -> TokenCipher:
    return TokenCipher(generate_key())


def _installation(
    *,
    user_id: str = "U1",
    user_token: str | None = "xoxp-user-1",
    user_scopes: tuple[str, ...] = USER_SCOPES,
    bot_token: str | None = "xoxb-bot",
    team_id: str | None = "T1",
    enterprise_id: str | None = None,
    is_enterprise_install: bool = False,
) -> SlackInstallation:
    return SlackInstallation(
        team_id=team_id,
        team_name="Acme",
        enterprise_id=enterprise_id,
        enterprise_name=None,
        is_enterprise_install=is_enterprise_install,
        app_id="A1",
        bot_token=bot_token,
        bot_id="B1",
        bot_user_id="UBOT",
        bot_scopes=("commands", "chat:write"),
        user_id=user_id,
        user_token=user_token,
        user_scopes=user_scopes,
    )


async def _count(session: AsyncSession, model: type, *where: object) -> int:
    stmt = select(func.count()).select_from(model)
    for w in where:
        stmt = stmt.where(w)  # type: ignore[arg-type]
    return (await session.execute(stmt)).scalar_one()


async def test_install_creates_the_workspace_and_both_tokens(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    workspace = await save_installation(session, cipher, _installation())

    assert workspace.platform is Platform.SLACK
    assert (workspace.external_id, workspace.name) == ("T1", "Acme")

    install = await find_install(session, cipher, team_id="T1")
    assert install is not None
    assert install.bot_token == "xoxb-bot"
    assert (install.bot_id, install.bot_user_id, install.app_id) == ("B1", "UBOT", "A1")
    assert install.installed_by == "U1"

    token = await find_user_token(session, cipher, user_id="U1", team_id="T1")
    assert token is not None
    assert token.token == "xoxp-user-1"
    assert token.missing_scopes == ()


async def test_tokens_are_never_stored_in_plain_text(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    await save_installation(session, cipher, _installation())

    stored_bot = (await session.execute(select(Install.bot_token_encrypted))).scalar_one()
    stored_user = (await session.execute(select(UserToken.token_encrypted))).scalar_one()
    assert stored_bot is not None and stored_user is not None
    assert b"xoxb-bot" not in stored_bot
    assert b"xoxp-user-1" not in stored_user
    # Someone with the database but not TOKEN_ENCRYPTION_KEY gets nothing.
    other = TokenCipher(generate_key())
    with pytest.raises(TokenCipherError):
        await find_install(session, other, team_id="T1")
    with pytest.raises(TokenCipherError):
        await find_user_token(session, other, user_id="U1", team_id="T1")


async def test_a_second_member_connecting_keeps_the_first_install(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    await save_installation(session, cipher, _installation(user_id="U1"))
    await save_installation(session, cipher, _installation(user_id="U2", user_token="xoxp-user-2"))

    assert await _count(session, Workspace) == 1
    assert await _count(session, Install) == 1
    assert await _count(session, UserToken) == 2

    install = await find_install(session, cipher, team_id="T1")
    assert install is not None and install.installed_by == "U1"  # not overwritten by U2
    first = await find_user_token(session, cipher, user_id="U1", team_id="T1")
    second = await find_user_token(session, cipher, user_id="U2", team_id="T1")
    assert first is not None and first.token == "xoxp-user-1"
    assert second is not None and second.token == "xoxp-user-2"


async def test_reinstalling_refreshes_the_token_in_place(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    await save_installation(session, cipher, _installation())
    await save_installation(
        session, cipher, _installation(bot_token="xoxb-new", user_token="xoxp-new")
    )

    assert await _count(session, Install) == 1
    assert await _count(session, UserToken) == 1
    install = await find_install(session, cipher, team_id="T1")
    token = await find_user_token(session, cipher, user_id="U1", team_id="T1")
    assert install is not None and install.bot_token == "xoxb-new"
    assert token is not None and token.token == "xoxp-new"


async def test_connecting_without_bot_scopes_leaves_the_install_alone(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    """Slack can return a user token only; that mustn't wipe the bot token."""
    await save_installation(session, cipher, _installation())
    await save_installation(
        session, cipher, _installation(user_id="U2", user_token="xoxp-2", bot_token=None)
    )

    install = await find_install(session, cipher, team_id="T1")
    assert install is not None and install.bot_token == "xoxb-bot"


async def test_missing_scopes_is_reported_for_an_older_token(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    older = tuple(s for s in USER_SCOPES if s != "search:read.private")
    await save_installation(session, cipher, _installation(user_scopes=older))

    token = await find_user_token(session, cipher, user_id="U1", team_id="T1")
    assert token is not None
    assert token.missing_scopes == ("search:read.private",)


async def test_unknown_workspace_and_unknown_member_are_just_absent(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    await save_installation(session, cipher, _installation())
    assert await find_install(session, cipher, team_id="T-other") is None
    assert await find_user_token(session, cipher, user_id="U9", team_id="T1") is None
    assert await find_user_token(session, cipher, user_id="U1", team_id="T-other") is None


async def test_revoking_a_member_token_empties_it(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    await save_installation(session, cipher, _installation(user_id="U1"))
    await save_installation(session, cipher, _installation(user_id="U2", user_token="xoxp-2"))

    assert await revoke_user_tokens(session, user_ids=["U1"], team_id="T1") == 1

    assert await find_user_token(session, cipher, user_id="U1", team_id="T1") is None
    assert await find_user_token(session, cipher, user_id="U2", team_id="T1") is not None
    row = (
        await session.execute(select(UserToken).where(UserToken.external_user_id == "U1"))
    ).scalar_one()
    assert row.status is InstallStatus.REVOKED
    assert row.token_encrypted is None and row.scopes == []
    assert row.revoked_at is not None
    # The bot install is untouched: only that person's token went away.
    assert await find_install(session, cipher, team_id="T1") is not None


async def test_revoking_is_idempotent_and_quiet_about_strangers(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    await save_installation(session, cipher, _installation())
    assert await revoke_user_tokens(session, user_ids=["U1"], team_id="T1") == 1
    assert await revoke_user_tokens(session, user_ids=["U1"], team_id="T1") == 0
    assert await revoke_user_tokens(session, user_ids=["U9"], team_id="T1") == 0
    assert await revoke_user_tokens(session, user_ids=[], team_id="T1") == 0
    assert await revoke_user_tokens(session, user_ids=["U1"], team_id="T-other") == 0


async def test_revoking_all_member_tokens(session: AsyncSession, cipher: TokenCipher) -> None:
    await save_installation(session, cipher, _installation(user_id="U1"))
    await save_installation(session, cipher, _installation(user_id="U2", user_token="xoxp-2"))
    assert await revoke_all_user_tokens(session, team_id="T1") == 2
    assert await find_user_token(session, cipher, user_id="U2", team_id="T1") is None


async def test_revoking_the_install_keeps_the_workspace(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    await save_installation(session, cipher, _installation())
    assert await revoke_install(session, team_id="T1") is True

    assert await find_install(session, cipher, team_id="T1") is None
    assert await get_workspace(session, Platform.SLACK, "T1") is not None
    row = (await session.execute(select(Install))).scalar_one()
    assert row.status is InstallStatus.REVOKED and row.bot_token_encrypted is None
    assert await revoke_install(session, team_id="T1") is False


async def test_uninstalling_deletes_the_member_tokens_too(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    """ "Remove app" has to mean "forget everything", tokens included."""
    await save_installation(session, cipher, _installation())
    assert await remove_workspace(session, Platform.SLACK, "T1") is True
    await session.flush()

    assert await _count(session, UserToken) == 0
    assert await _count(session, Install) == 0
    assert await _count(session, Workspace, Workspace.platform == Platform.SLACK) == 0


async def test_an_org_wide_install_is_stored_under_the_enterprise(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    await save_installation(
        session,
        cipher,
        _installation(team_id=None, enterprise_id="E1", is_enterprise_install=True),
    )

    workspace = await get_workspace(session, Platform.SLACK, "E1")
    assert workspace is not None
    install = await find_install(
        session, cipher, team_id=None, enterprise_id="E1", is_enterprise_install=True
    )
    assert install is not None
    assert install.is_enterprise_install is True
    assert install.team_id is None and install.enterprise_id == "E1"
    token = await find_user_token(
        session,
        cipher,
        user_id="U1",
        team_id=None,
        enterprise_id="E1",
        is_enterprise_install=True,
    )
    assert token is not None


async def test_a_grid_workspace_install_is_still_keyed_by_team(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    """Installed into one workspace of an org: the team id is what identifies it."""
    await save_installation(session, cipher, _installation(team_id="T1", enterprise_id="E1"))
    assert await get_workspace(session, Platform.SLACK, "T1") is not None
    install = await find_install(session, cipher, team_id="T1", enterprise_id="E1")
    assert install is not None and install.enterprise_id == "E1"
    assert install.is_enterprise_install is False


async def test_an_install_with_no_ids_at_all_is_refused(
    session: AsyncSession, cipher: TokenCipher
) -> None:
    with pytest.raises(SlackInstallError):
        await save_installation(session, cipher, _installation(team_id=None, enterprise_id=None))


def test_workspace_external_id_picks_the_right_id() -> None:
    assert workspace_external_id(team_id="T1", enterprise_id=None) == "T1"
    assert workspace_external_id(team_id="T1", enterprise_id="E1") == "T1"
    assert (
        workspace_external_id(team_id="T1", enterprise_id="E1", is_enterprise_install=True) == "E1"
    )
    with pytest.raises(SlackInstallError):
        workspace_external_id(team_id=None, enterprise_id=None)
    with pytest.raises(SlackInstallError):
        workspace_external_id(team_id="T1", enterprise_id=None, is_enterprise_install=True)
