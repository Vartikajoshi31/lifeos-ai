# LifeOS AI

An autonomous personal operations agent: you state a goal ("Organize my interview"), and the
system plans it, executes it with real tools, asks you before anything risky, verifies the result,
and remembers what it learned.

The design is specified in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Read it first — the
implementation is being delivered in the phases listed at the end of that document.

**Current phase: 0 — foundations.** Accounts, sessions, migrations, health checks and CI exist.
Goals, planning, tools, approvals and memory do not exist yet.

## Layout

| Path | What it is |
|---|---|
| `apps/api` | FastAPI backend (Python 3.12), SQLAlchemy + Alembic, JWT/Argon2 auth |
| `apps/web` | Next.js frontend (TypeScript, Tailwind) |
| `infra/docker` | Local Postgres (pgvector) and Redis |
| `docs` | Architecture and decision records |

## Running it locally

Requires Docker, [uv](https://docs.astral.sh/uv/) and Node 20+.

```bash
# dependencies, migrations and the API on :8000
./scripts/dev.sh

# in another shell: the web app on :3000
cd apps/web && npm install && npm run dev
```

`scripts/dev.sh` copies `.env.example` to `apps/api/.env` on first run. Replace
`LIFEOS_JWT_SECRET` with a real value in anything that is not your laptop:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

## Checks

```bash
cd apps/api
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run pytest -q                 # unit tests + integration tests (need Postgres and Redis)

cd ../web
npm run lint && npm run typecheck && npm test && npm run build
```

Integration tests talk to a real Postgres and Redis — they create and drop the `lifeos_test`
schema. Create the database once with:

```bash
docker exec lifeos-dev-postgres-1 psql -U lifeos -d postgres -c "CREATE DATABASE lifeos_test"
```

## What Phase 0 deliberately does not do

No LLM calls, no third-party integrations, no agent loop. Those arrive in Phases 1-3 so that every
one of them lands on top of a durable state machine and an approval gate rather than beside it.
