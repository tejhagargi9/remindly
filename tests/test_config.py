import pytest
from pydantic import ValidationError

from remindly_core.config import Settings


def test_defaults_are_safe_for_development() -> None:
    s = Settings(_env_file=None)
    assert s.environment == "development"
    assert s.discord_bot_token is None
    assert not s.langfuse_enabled


def test_production_requires_security_secrets() -> None:
    with pytest.raises(ValidationError, match="token_encryption_key, jwt_secret"):
        Settings(environment="production", _env_file=None)


def test_secrets_are_not_printed() -> None:
    s = Settings(jwt_secret="super-secret", _env_file=None)
    assert "super-secret" not in repr(s)


def test_confidence_threshold_is_bounded() -> None:
    with pytest.raises(ValidationError):
        Settings(check_confidence_threshold=1.5, _env_file=None)


def test_empty_values_mean_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    s = Settings(_env_file=None)
    assert s.token_encryption_key is None
    assert s.groq_api_key is None


def test_importing_llm_does_not_load_dotenv() -> None:
    import os

    import remindly_core.llm  # noqa: F401

    assert os.environ.get("LITELLM_MODE") == "PRODUCTION"
