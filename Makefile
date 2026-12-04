# Common tasks. On Windows without make, run the commands after each target directly.
COMPOSE = docker compose -f infra/docker-compose.yml

.PHONY: install up deps down logs migrate migration test test-unit lint format

install:   ## Install Python dependencies into .venv
	uv sync

up:        ## Start everything: Postgres, Redis, migrations, API, worker
	$(COMPOSE) up -d --build

deps:      ## Start only Postgres and Redis (run services from your editor)
	$(COMPOSE) up -d db redis

down:      ## Stop everything (data is kept in the pgdata volume)
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f api worker

migrate:   ## Apply database migrations
	uv run alembic -c infra/alembic.ini upgrade head

migration: ## New migration from model changes: make migration m="add foo"
	uv run alembic -c infra/alembic.ini revision --autogenerate -m "$(m)"

test:      ## Unit + integration tests (needs `make deps`)
	uv run pytest

test-unit: ## Unit tests only, nothing needs to be running
	uv run pytest -m "not integration"

lint:      ## Ruff, formatting check, mypy, and model/migration drift
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy packages/core/src apps/api/src apps/worker/src apps/discord_bot/src tests
	uv run alembic -c infra/alembic.ini check

format:
	uv run ruff format .
	uv run ruff check --fix .
