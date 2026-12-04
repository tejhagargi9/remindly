"""Settings for every Remindly service, read from environment variables (and `.env`).

One `Settings` object is shared by the API, the worker and the Discord bot so
they can't drift apart. Secrets are `SecretStr`, so they never show up in logs
or reprs.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # `KEY=` with nothing after it means "not set", not an empty secret.
        env_ignore_empty=True,
    )

    environment: Environment = "development"
    log_level: str = "INFO"

    # Storage and queue
    database_url: str = "postgresql+asyncpg://remindly:remindly@127.0.0.1:5432/remindly"
    redis_url: str = "redis://127.0.0.1:6379/0"

    # Models (LiteLLM model strings, so the provider can change without code changes).
    llm_classify_model: str = "anthropic/claude-opus-5-5"
    llm_extract_model: str = "anthropic/claude-opus-5-5"
    llm_judge_model: str = "anthropic/claude-opus-5-5"
    embedding_model: str = "voyage/voyage-3.5-lite"
    # Must match the vector column size in the database (see models.EMBEDDING_DIMENSIONS).
    embedding_dimensions: int = 1024

    # Provider API keys, handed to LiteLLM explicitly (see llm.configure_llm).
    groq_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    voyage_api_key: SecretStr | None = None

    # Check engine
    check_confidence_threshold: float = Field(default=0.6, ge=0.0, le=1.0)

    # Discord
    discord_bot_token: SecretStr | None = None
    discord_client_id: str | None = None
    discord_client_secret: SecretStr | None = None
    # Register slash commands in this one server instantly (development only).
    # Without it they are registered globally.
    discord_dev_guild_id: str | None = None

    # Slack
    slack_client_id: str | None = None
    slack_client_secret: SecretStr | None = None
    slack_signing_secret: SecretStr | None = None
    slack_app_token: SecretStr | None = None

    # Security
    token_encryption_key: SecretStr | None = None
    jwt_secret: SecretStr | None = None

    # Public URLs
    public_api_url: str = "http://localhost:8000"
    public_app_url: str = "http://localhost:3000"

    # Observability (each is off unless configured)
    sentry_dsn: SecretStr | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"

    @model_validator(mode="after")
    def _require_production_secrets(self) -> Settings:
        if self.environment == "production":
            missing = [
                name
                for name in ("token_encryption_key", "jwt_secret")
                if getattr(self, name) is None
            ]
            if missing:
                raise ValueError(f"Missing required production settings: {', '.join(missing)}")
        return self

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache
def get_settings() -> Settings:
    """The process-wide settings. Tests can call `get_settings.cache_clear()`."""
    return Settings()
