# Approval workflow

Monolith implementation of the approval-queue design: create/update/delete/restore
requests that need approval before they take effect. Cars is the first module.

## Stack

- FastAPI
- SQLAlchemy asyncio + psycopg
- Alembic (baseline applies the verified Postgres schema)

## Create signing keys

Create a local P-256 signing key before starting the API. Keep the private key
outside the image and source control. Compose mounts this directory read-only.

```bash
install -d -m 700 tmp/auth
(umask 077 && openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out tmp/auth/current.key.pem)
openssl pkey -in tmp/auth/current.key.pem -pubout -out tmp/auth/current.pub.pem
```

For rotation, deploy the new public key to every API instance first, then deploy
the new private key and switch `AUTH_SIGNING_KID`. Use a new ID for every key and
retain the old public key until the access tokens signed with it have expired.
Set a deployment-specific issuer and audience if multiple environments share
verification infrastructure.

## Run with Docker

```bash
docker compose up --build
```

- API: http://localhost:8000
- Postgres published on host port **5433** (avoids clashing with a local 5432)
- The one-shot `migrate` service runs `alembic upgrade head` before the API starts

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

## Authentication and access administration

Provision the first identity administrator from a trusted operator terminal:

```bash
docker compose exec api python -m app.identity.cli --name "Approval Admin" --username approval-admin
```

For a host-run API, use `uv run python -m app.identity.cli` with the same arguments.
The command prints a one-time activation token. Deliver it through a trusted
channel. Pass `--existing-user-id` to provision an existing audit actor without
changing their ID.

1. Submit the activation token and a password of at least 15 characters to
   `POST /auth/activate` as `{"token": "...", "password": "..."}`. Activation
   tokens expire after 24 hours.
2. Call `POST /auth/login` with `{"identifier": "...", "password": "..."}`.
   The identifier accepts the username or a provisioned email address.
3. Send `Authorization: Bearer <access_token>` on protected API calls. For JSON
   clients, send `{"refresh_token": "..."}` to `POST /auth/refresh` and replace
   the stored pair with the returned pair. Serialize refreshes per session,
   since presenting a used refresh token revokes the session.
4. Use `POST /auth/logout` with a bearer access token or the current refresh
   token for one session, or
   authenticated `POST /auth/logout-all` for all of the user's sessions.

For a same-origin browser deployment over HTTPS, set `AUTH_BROWSER_ORIGIN`,
send `"use_cookie": true` at login, and keep the access token in memory.
Refresh and logout use the Secure, HttpOnly, SameSite cookie and require the
configured Origin. The token response omits the refresh token in cookie mode.

Use `/identity/roles`, `/identity/permissions`, and `/identity/users` to
manage access. The bootstrap role grants identity administration. Workflow,
module configuration, and scheduled-job permissions are assigned separately.
The user administration API issues activation tokens and supports
admin-assisted recovery through `POST /identity/users/{id}/credential-token`.
After verifying the user's identity, the administrator delivers the reset
token through a trusted channel. It expires after 30 minutes and is redeemed
at `POST /auth/reset-password`. The app has no email delivery dependency.

Review permissions use `request.decide.<module>.<permission_key>`. The module
steps API returns each stable key. Pass that key back when reordering a step.
For pre-migration request snapshots, the catalog includes legacy review grants
derived from their snapshotted step names. Delete and restore require
`request.submit` plus `request.submit.<module>.delete` or
`request.submit.<module>.restore`. A global reviewer can use `request.decide`,
and an administrator who only needs cross-module reads can use
`request.view.all`. Both also need `request.view` for read endpoints.

## Code organization

- `app.workflow` owns drafts, requests, review decisions, submission, and workflow cleanup.
- `app.identity` owns users, roles, credentials, and sessions. Other features receive an authenticated actor and apply their own rules.
- `app.modules` owns module policy, review steps, and handler registration. `app.cars` owns car request validation and record writes.
- `app.jobs` runs maintenance operations owned by the features. Database configuration and HTTP error handling are shared under `app.core`.

Submission and approval each commit once at their workflow entry point. A handler uses the caller's database session, so record writes, request transitions, and history stay in the same transaction. Alembic remains responsible for the shared schema.

Cars endpoints and generic `POST /requests` share the submission service. That service and draft submission validate payloads through the registered module handler before writing a request.

Register each handler in `app.modules.registry` and seed its module row through Alembic. Apply the migration before starting the API. Startup verifies that all registered handlers have a database row and all non-retired database modules have a handler. To retire a module, set `deleted_at` and `is_active = false` and call `expire_open_requests_for_module(module_id)` in the same migration transaction. The module admin API edits approval policy and review steps.

## Submit paths

| Path | Endpoint |
|------|----------|
| Cars create (preferred) | `POST /cars/requests` |
| Cars update / delete / restore | `POST /cars/requests/update`, `/delete`, `/restore` |
| Save WIP then submit | `POST /drafts` → `POST /drafts/{id}/submit` |
| Submit approval request | `POST /requests` |

## Main surfaces

**Cars:** `GET /cars` lists cars and `GET /cars/{car_id}` reads one. Both require `cars.view` and exclude soft-deleted records. Create, update, delete, and restore go through approval requests.\
**Drafts:** open / list / get / edit / discard / collaborators / submit  
**Requests:** generic submit, list mine, reviewer queue, get, history, decisions, comments, approve / reject / edit / withdraw / resubmit / discard  
**Modules:** list / get / patch approval policy / replace approval steps\
**Jobs (API):** expire, draft cleanup, ensure partitions, prune **dry-run only**, maintenance preview  
**Jobs (scheduler):** Compose `scheduler` service runs supercronic on the designed cadence (`python -m app.jobs.runner …`). Destructive prune uses `MAINTENANCE_DATABASE_URL` (`approval_maint`) and appends to `PRUNE_LOG_PATH` outside the database.

History is monthly-partitioned (`schema/optional-history-partitioning.sql`, Alembic `0002`). Roles: `approval_app` / `approval_maint` (Alembic `0003`).

Decisions locked for this project: monolith; no self-approve when
`requires_approval` is true; controller permission checks; FastAPI +
SQLAlchemy/Alembic; schema applied as verified SQL with an Alembic baseline.
