# syntax=docker/dockerfile:1
# One image for every Python service (API, worker, Discord bot, migrations);
# docker-compose picks the command.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
WORKDIR /app

# Install dependencies first (cached unless the lockfile or manifests change).
COPY pyproject.toml uv.lock ./
COPY packages/core/pyproject.toml packages/core/pyproject.toml
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY apps/worker/pyproject.toml apps/worker/pyproject.toml
COPY apps/discord_bot/pyproject.toml apps/discord_bot/pyproject.toml
# No cache mount: Railway wants its id prefixed with the building service's
# own id, and three services build from this one file.
RUN uv sync --frozen --no-dev --no-install-workspace \
      --package remindly-api --package remindly-worker --package remindly-discord

# Then the source.
COPY packages/core packages/core
COPY apps/api apps/api
COPY apps/worker apps/worker
COPY apps/discord_bot apps/discord_bot
COPY infra/alembic.ini infra/alembic.ini
COPY infra/migrations infra/migrations
RUN uv sync --frozen --no-dev \
      --package remindly-api --package remindly-worker --package remindly-discord

RUN useradd --create-home --uid 10001 remindly
USER remindly

# Shell form so $PORT is expanded by the shell; `exec` so uvicorn, not sh,
# receives SIGTERM on redeploys. Railway and docker-compose both override this
# for the worker/discord_bot/migrate services.
CMD exec uvicorn remindly_api.main:app --host 0.0.0.0 --port ${PORT:-8000}
