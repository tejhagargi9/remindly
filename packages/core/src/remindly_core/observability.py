"""Structured logging and Sentry, set up once per process."""

from __future__ import annotations

import logging
import sys

import sentry_sdk
import structlog

from remindly_core.config import Settings

_configured = False


def configure_observability(settings: Settings, service: str) -> None:
    """Set up JSON logs (console-friendly in development) and Sentry if a DSN is set."""
    global _configured
    if _configured:
        return
    _configured = True

    level = logging.getLevelNamesMapping().get(settings.log_level.upper(), logging.INFO)
    logging.basicConfig(stream=sys.stdout, level=level, format="%(message)s")

    renderer: structlog.typing.Processor = (
        structlog.dev.ConsoleRenderer()
        if settings.environment == "development"
        else structlog.processors.JSONRenderer()
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        cache_logger_on_first_use=True,
    )
    structlog.contextvars.bind_contextvars(service=service)

    if settings.sentry_dsn is not None:
        sentry_sdk.init(
            dsn=settings.sentry_dsn.get_secret_value(),
            environment=settings.environment,
            server_name=service,
            traces_sample_rate=0.1 if settings.environment == "production" else 1.0,
            # Request bodies can hold chat messages (user content): never send them.
            # Sentry 3 leaves user PII out by default (data_collection={}).
            max_request_body_size="never",
        )


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(name)
    return logger
