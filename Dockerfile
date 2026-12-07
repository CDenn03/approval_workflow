FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY alembic ./alembic
COPY alembic.ini ./
COPY schema ./schema
COPY docker/entrypoint.sh ./docker/entrypoint.sh
COPY docker/scheduler-entrypoint.sh ./docker/scheduler-entrypoint.sh
COPY docker/crontab ./docker/crontab

ARG TARGETARCH=amd64
RUN chmod +x ./docker/entrypoint.sh ./docker/scheduler-entrypoint.sh \
    && uv sync --frozen --no-dev \
    && apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && curl -fsSL -o /usr/local/bin/supercronic \
         "https://github.com/aptible/supercronic/releases/download/v0.2.33/supercronic-linux-${TARGETARCH}" \
    && chmod +x /usr/local/bin/supercronic \
    && apt-get purge -y curl \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

EXPOSE 8000

ENTRYPOINT ["./docker/entrypoint.sh"]
