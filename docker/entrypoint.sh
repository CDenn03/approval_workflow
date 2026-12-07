#!/bin/sh
set -e

# Use the venv from image build (uv sync --no-dev). Do not `uv run` here:
# that may try to sync the default "dev" group and hit the network.
.venv/bin/alembic upgrade head
exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
