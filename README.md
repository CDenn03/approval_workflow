# Approval workflow

Monolith implementation of the approval-queue design: create/update/delete/restore
requests that need approval before they take effect. Cars is the first module.

## Stack

- FastAPI
- SQLAlchemy asyncio + psycopg
- Alembic (baseline applies the verified Postgres schema)

## Run with Docker

```bash
docker compose up --build
```

- API: http://localhost:8000
- Postgres published on host port **5433** (avoids clashing with a local 5432)
- On start the API runs `alembic upgrade head` then serves the app

Stop and remove containers (keep the DB volume):

```bash
docker compose down
```

## Local setup (without containers for the API)

```bash
cp .env.example .env
docker compose up -d db
uv sync
uv run alembic upgrade head
uv run fastapi dev src/app/main.py
```

Stub auth headers:

- `X-User-Id`: existing `users.id`
- `X-Permissions`: comma-separated, e.g. `draft.manage`

## Current slice

Schema + cars module seed + draft CRUD, including S1 draft sharing
(owner invites collaborators; only the owner discards).

Decisions locked for this project: monolith; no self-approve when
`requires_approval` is true; controller permission checks; FastAPI +
SQLAlchemy/Alembic; schema applied as verified SQL with an Alembic baseline.
