#!/usr/bin/env bash
# Bring up local dependencies, apply migrations and run the API.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

docker compose -f "$repo_root/infra/docker/docker-compose.dev.yml" up -d --wait

cd "$repo_root/apps/api"
[ -f .env ] || cp "$repo_root/.env.example" .env
uv sync --extra dev
uv run alembic upgrade head
uv run uvicorn lifeos.main:app --reload --port 8000
