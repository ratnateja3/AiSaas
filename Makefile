.PHONY: up down migrate test lint format help

# Default target
all: lint test

help:
	@echo "Available commands:"
	@echo "  make up       - Start PostgreSQL, Redis, and MinIO in Docker"
	@echo "  make down     - Stop all Docker services"
	@echo "  make migrate  - Run database migrations via Alembic"
	@echo "  make test     - Run test suite with pytest"
	@echo "  make lint     - Run code quality checks (ruff + mypy)"
	@echo "  make format   - Auto-format code using ruff"

up:
	docker compose up -d

down:
	docker compose down

migrate:
	python -m alembic upgrade head

test:
	python -m pytest -v

lint:
	python -m ruff check .
	python -m mypy apps/api packages/shared

format:
	python -m ruff check --fix .
	python -m ruff format .
