"""The privacy rules the database enforces (see remindly_core.models)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from remindly_core.models import (
    EMBEDDING_DIMENSIONS,
    Channel,
    Fact,
    FactEmbedding,
    FactKind,
    Message,
    Platform,
    Workspace,
)

pytestmark = pytest.mark.integration


async def _seed(session: AsyncSession) -> tuple[Workspace, Message, Fact]:
    ws = Workspace(platform=Platform.DISCORD, external_id="guild-1", name="Acme")
    session.add(ws)
    await session.flush()
    ch = Channel(workspace_id=ws.id, external_id="chan-1", name="payments", is_allowed=True)
    session.add(ch)
    await session.flush()
    msg = Message(
        workspace_id=ws.id,
        channel_id=ch.id,
        external_id="m-1",
        author_external_id="u-1",
        author_name="Ravi",
        content="Anything touching payment retries needs migration 0087 first.",
        sent_at=datetime(2026, 10, 14, tzinfo=UTC),
    )
    session.add(msg)
    await session.flush()
    fact = Fact(
        workspace_id=ws.id,
        source_message_id=msg.id,
        kind=FactKind.REQUIREMENT,
        statement="Payment retry changes need orders DB migration 0087 before deploy.",
        entities={"services": ["orders-db"]},
        confidence=0.9,
        prompt_version="extract-v0",
    )
    session.add(fact)
    await session.flush()
    session.add(
        FactEmbedding(
            fact_id=fact.id,
            workspace_id=ws.id,
            model="test",
            embedding=[0.1] * EMBEDDING_DIMENSIONS,
        )
    )
    await session.flush()
    return ws, msg, fact


async def _count(session: AsyncSession, model: type) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_channels_are_not_read_by_default(session: AsyncSession) -> None:
    ws = Workspace(platform=Platform.DISCORD, external_id="guild-2", name="Beta")
    session.add(ws)
    await session.flush()
    ch = Channel(workspace_id=ws.id, external_id="c", name="general")
    session.add(ch)
    await session.flush()
    await session.refresh(ch)
    assert ch.is_allowed is False


async def test_deleting_a_message_deletes_its_facts(session: AsyncSession) -> None:
    _, msg, _ = await _seed(session)
    await session.delete(msg)
    await session.flush()
    session.expunge_all()
    assert await _count(session, Fact) == 0
    assert await _count(session, FactEmbedding) == 0


async def test_deleting_a_workspace_wipes_everything(session: AsyncSession) -> None:
    ws, _, _ = await _seed(session)
    await session.delete(ws)
    await session.flush()
    session.expunge_all()
    for model in (Channel, Message, Fact, FactEmbedding):
        assert await _count(session, model) == 0, model.__name__


async def test_vector_search_works(session: AsyncSession) -> None:
    ws, _, fact = await _seed(session)
    query = [0.1] * EMBEDDING_DIMENSIONS
    row = (
        await session.execute(
            select(FactEmbedding.fact_id, FactEmbedding.embedding.cosine_distance(query))
            .where(FactEmbedding.workspace_id == ws.id)
            .order_by(FactEmbedding.embedding.cosine_distance(query))
            .limit(1)
        )
    ).one()
    assert row[0] == fact.id
    assert row[1] == pytest.approx(0.0, abs=1e-6)
