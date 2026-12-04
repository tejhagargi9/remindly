"""Secrets never reach the AI model (remindly_core.redact)."""

from __future__ import annotations

import pytest

from remindly_core.redact import REDACTED, redact


@pytest.mark.parametrize(
    "secret",
    [
        # Built from parts so no real-looking key sits in the repo.
        "sk-" + "proj-" + "abcdefghijklmnopqrstuvwx1234",
        "sk-" + "ant-api03-" + "abcdefghijklmnopqrstuv",
        "sk_" + "live_" + "51Habcdefghijklmnopqrstu",
        "gsk" + "_abcdefghijklmnopqrstuvwxyz0123",
        "xox" + "b-1234567890-abcdefghijkl",
        "gh" + "p_abcdefghijklmnopqrstuvwxyz0123456789",
        "AKIA" + "IOSFODNN7EXAMPLE",
        "AI" + "zaSyA-abcdefghijklmnopqrstuvwxyz12345",
        "eyJ" + "hbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N",
    ],
)
def test_known_token_formats_are_removed(secret: str) -> None:
    out = redact(f"here you go: {secret} thanks")
    assert secret not in out
    assert REDACTED in out
    assert out.startswith("here you go:") and out.endswith("thanks")


def test_labelled_values_keep_the_label() -> None:
    assert redact("the db password: hunter2 for now") == f"the db password: {REDACTED} for now"
    assert redact("API_KEY=abc123") == f"API_KEY={REDACTED}"


def test_connection_string_credentials() -> None:
    out = redact("use postgres://admin:s3cret@db.internal:5432/app")
    assert "s3cret" not in out and "db.internal:5432/app" in out


def test_private_key_block() -> None:
    key = "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----"
    assert redact(f"key:\n{key}\nok") == f"key:\n{REDACTED}\nok"


def test_ordinary_chat_is_untouched() -> None:
    text = "PR #412 needs migration 0087 before deploy. Launch moved to the 18th."
    assert redact(text) == text
