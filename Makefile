# Common tasks. Run `make` or `make help` to list them.

.DEFAULT_GOAL := help
.PHONY: help env install lint format typecheck test check build up up-ghcr down logs

COMPOSE := docker compose
COMPOSE_GHCR := docker compose -f docker-compose.yml -f compose.ghcr.yml

help: ## List the available tasks
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*## "}; {printf "  %-10s %s\n", $$1, $$2}'

env: ## Create .env with random broker passwords (never changes an existing one)
	@scripts/make-env.sh

install: ## Install dependencies and the pre-commit hooks
	uv sync --all-packages
	uv run pre-commit install

lint: ## Lint with ruff
	uv run ruff check .

format: ## Format with ruff
	uv run ruff format .

typecheck: ## Type-check with mypy
	scripts/typecheck.sh

test: ## Run the tests
	uv run pytest

check: ## Everything CI checks: lockfile, lint, format, types, tests
	uv lock --check
	uv run ruff check .
	uv run ruff format --check .
	scripts/typecheck.sh
	uv run pytest

build: ## Build every image from source
	$(COMPOSE) build

up: ## Build from source and start the whole system
	$(COMPOSE) up --build

up-ghcr: ## Start the system from the published images (GREENHOUSE_TAG)
	$(COMPOSE_GHCR) up

down: ## Stop and remove the containers
	$(COMPOSE) down

logs: ## Follow the logs of every service
	$(COMPOSE) logs -f
