#!/bin/sh
set -e

# Render crontab from config env vars so compose/ops can override cadence.
CRON_FILE=/tmp/approval.crontab
cat > "$CRON_FILE" <<EOF
${EXPIRY_SWEEP_CRON:-0 * * * *} cd /app && .venv/bin/python -m app.jobs.runner expire
${DRAFT_CLEANUP_CRON:-15 0 * * *} cd /app && .venv/bin/python -m app.jobs.runner cleanup-drafts
${HISTORY_PARTITION_CRON:-0 2 1 * *} cd /app && .venv/bin/python -m app.jobs.runner ensure-partitions
${HISTORY_PRUNE_CRON:-0 3 1 * *} cd /app && .venv/bin/python -m app.jobs.runner prune --execute
EOF

mkdir -p "$(dirname "${PRUNE_LOG_PATH:-/var/log/approval/prune.jsonl}")"
exec /usr/local/bin/supercronic "$CRON_FILE"
