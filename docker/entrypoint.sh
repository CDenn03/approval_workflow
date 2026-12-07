#!/bin/sh
set -e

# Migrations run in the compose `migrate` service (as postgres) so role
# grants from 0003 apply. The API process uses the least-privilege app role.
exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
