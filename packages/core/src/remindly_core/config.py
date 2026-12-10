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
    llm_classify_model: str = "groq/openai/gpt-oss-20b"
    llm_extract_model: str = "groq/openai/gpt-oss-120b"
    llm_judge_model: str = "groq/openai/gpt-oss-120b"
    embedding_model: str = "voyage/voyage-3.5-lite"
    # Must match the vector column size in the database (see models.EMBEDDING_DIMENSIONS).
    embedding_dimensions: int = 1024
    # Our own pacing, kept under the provider's limit (Groq free tier: 8,000/min).
    llm_tokens_per_minute: int = Field(default=7000, gt=0)

    # Memory pipeline
    backfill_days: int = Field(default=90, ge=0)
    backfill_max_messages_per_channel: int = Field(default=5000, ge=0)
    # Messages further apart than this (with no reply link) start a new conversation.
    thread_gap_minutes: int = Field(default=30, gt=0)
    thread_max_messages: int = Field(default=50, gt=1)
    # Wait until a conversation has been quiet this long before extracting facts.
    extraction_quiet_seconds: int = Field(default=120, ge=0)

    # Provider API keys, handed to LiteLLM explicitly (see llm.configure_llm).
    groq_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    voyage_api_key: SecretStr | None = None

    # Check engine
    check_confidence_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    check_max_nudges: int = Field(default=3, ge=1)
    # Facts shown to the judge per check.
    check_max_evidence: int = Field(default=8, ge=1)
    # Same team + channel + draft within this window reuses the result.
    check_cache_seconds: int = Field(default=600, ge=0)
    # A check is interactive: give up on the LLM (and fall back) rather than make
    # the user wait.
    check_llm_max_wait_seconds: float = Field(default=4.0, ge=0)
    check_llm_timeout_seconds: float = Field(default=8.0, gt=0)

    # Discord
    discord_bot_token: SecretStr | None = None
    discord_client_id: str | None = None
    discord_client_secret: SecretStr | None = None
    # Register slash commands in this one server instantly (development only).
    # Without it they are registered globally.
    discord_dev_guild_id: str | None = None

    # Slack. Everything goes over HTTPS (Slack requires an HTTPS redirect URL,
    # so local dev needs a tunnel anyway and Socket Mode would buy nothing).
    slack_client_id: str | None = None
    slack_client_secret: SecretStr | None = None
    slack_signing_secret: SecretStr | None = None

    # Slack live search (assistant.search.context), the evidence source for a
    # Slack check. Slack's own limits are the reason for every default here: the
    # docs ask for fewer than 10 calls per user request, and cap a member at
    # about 10 calls a minute and `limit` at 20 results.
    slack_search_max_queries: int = Field(default=2, ge=1, le=5)
    slack_search_limit: int = Field(default=20, ge=1, le=20)
    # Ignore anything older than this (0 searches all of history).
    slack_search_days: int = Field(default=90, ge=0)
    # Our own pacing per member, kept under Slack's ~10/min.
    slack_search_per_minute: int = Field(default=8, ge=1)
    # A check is interactive: give up on the search rather than make them wait.
    slack_search_timeout_seconds: float = Field(default=4.0, gt=0)

    # Security
    token_encryption_key: SecretStr | None = None
    jwt_secret: SecretStr | None = None
    # Shared secret for /internal/* (called by the Discord bot and Slack handlers).
    internal_api_token: SecretStr | None = None

    # Public URLs
    public_api_url: str = "http://localhost:8000"
    public_app_url: str = "http://localhost:3000"

    # Dashboard sign-in ("Sign in with Slack", OpenID Connect)
    session_ttl_hours: int = Field(default=24 * 14, gt=0)
    session_cookie_name: str = "remindly_session"
    # Left empty in development, where the API and the dashboard are both on
    # localhost. In production both are subdomains of one site, so the cookie
    # needs the parent domain (".remindly.space") to be sent to the API.
    session_cookie_domain: str | None = None
    # "lax" everywhere it can be: in production the dashboard and the API are
    # both *.remindly.space, so Lax costs nothing and keeps the cookie off
    # cross-site requests. Local development is the exception — the dashboard
    # is on localhost but Slack demands an HTTPS callback, so the cookie ends
    # up on the tunnel's domain and the two are cross-site. "none" there, which
    # the validator below ties to HTTPS.
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    # Where signing in lands, under PUBLIC_APP_URL. "/" in production, where
    # app.remindly.space is the dashboard; "/app" in development, where the
    # dashboard shares localhost:3000 with the marketing site. Any sign-in
    # error arrives as ?error= on this page, so it has to be the dashboard.
    dashboard_path: str = "/"
    dashboard_default_days: int = Field(default=30, gt=0)

    # Observability (each is off unless configured)
    sentry_dsn: SecretStr | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"

    @model_validator(mode="after")
    def _keep_the_session_cookie_sane(self) -> Settings:
        if self.environment == "production" and self.session_cookie_samesite == "none":
            raise ValueError(
                "SESSION_COOKIE_SAMESITE=none is for local development only: in "
                "production the dashboard and the API share a site, so 'lax' works "
                "and keeps the session cookie off cross-site requests."
            )
        return self

    @model_validator(mode="after")
    def _require_production_secrets(self) -> Settings:
        if self.environment == "production":
            missing = [
                name
                for name in ("token_encryption_key", "jwt_secret", "internal_api_token")
                if getattr(self, name) is None
            ]
            if missing:
                raise ValueError(f"Missing required production settings: {', '.join(missing)}")
        return self

    @property
    def session_cookie_secure(self) -> bool:
        """Only over HTTPS, except on a local http:// dashboard.

        SameSite=None is meaningless without it, and browsers drop such a
        cookie outright, so that case forces it on.
        """
        if self.session_cookie_samesite == "none":
            return True
        return not self.public_app_url.startswith("http://")

    @property
    def dashboard_origins(self) -> list[str]:
        """Who may call the API from a browser with cookies attached."""
        return [self.public_app_url.rstrip("/")]

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)

    def missing_slack_settings(self) -> list[str]:
        """Settings the Slack app needs that aren't set, as env var names.

        TOKEN_ENCRYPTION_KEY counts: Slack tokens are stored, and Remindly
        never stores a token it can't encrypt.
        """
        required = (
            "slack_client_id",
            "slack_client_secret",
            "slack_signing_secret",
            "token_encryption_key",
        )
        return [name.upper() for name in required if getattr(self, name) is None]

    @property
    def slack_enabled(self) -> bool:
        return not self.missing_slack_settings()


@lru_cache
def get_settings() -> Settings:
    """The process-wide settings. Tests can call `get_settings.cache_clear()`."""
    return Settings()
