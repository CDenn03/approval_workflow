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
- `X-Permissions`: comma-separated, e.g. `draft.manage,request.submit`
- Per-step decide tokens: `request.decide.<module>.<step_name>` (or wildcard `request.decide`)

## Submit paths

| Path | Endpoint |
|------|----------|
| Save WIP then submit | `POST /drafts` → `POST /drafts/{id}/submit` |
| Direct submit (no draft) | `POST /requests` |

## Main surfaces

**Drafts:** open / list / get / edit / discard / collaborators / submit  
**Requests:** direct submit, list mine, reviewer queue, get, history, decisions, comments, approve / reject / edit / withdraw / resubmit / discard  
**Modules:** list / get / patch policy / replace steps / retire (expires open requests)  
**Jobs:** `POST /jobs/expire-requests`, `POST /jobs/cleanup-drafts`, `POST /jobs/ensure-history-partitions`, `POST /jobs/prune-history?execute=false` (dry-run default; `execute=true` drops old partitions), `POST /jobs/maintenance` (includes ensure + prune preview)

History is monthly-partitioned (`schema/optional-history-partitioning.sql`, Alembic `0002`). Retention defaults to 84 months; prune is DDL and bypasses the append-only trigger by design.

Decisions locked for this project: monolith; no self-approve when
`requires_approval` is true; controller permission checks; FastAPI +
SQLAlchemy/Alembic; schema applied as verified SQL with an Alembic baseline.
