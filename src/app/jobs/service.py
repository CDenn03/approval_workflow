from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import DomainError
from app.workflow.drafts.cleanup import cleanup_stale_drafts
from app.workflow.requests.expiry import expire_stale_requests


async def ensure_history_partitions(session: AsyncSession) -> dict:
    settings = get_settings()
    months_ahead = settings.history_partition_months_ahead
    result = await session.execute(
        text("SELECT ensure_history_partitions(:months)"),
        {"months": months_ahead},
    )
    partitions = [row[0] for row in result]
    await session.commit()
    return {
        "months_ahead": months_ahead,
        "partitions": partitions,
    }


def _append_prune_log(payload: dict) -> str | None:
    settings = get_settings()
    path = Path(settings.prune_log_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, default=str) + "\n")
        return str(path)
    except OSError:
        # Still return the payload to the caller; logging is best-effort
        # when the path is not writable (e.g. local pytest).
        return None


async def prune_history_partitions(
    session: AsyncSession,
    *,
    execute: bool = False,
    allow_execute: bool = False,
) -> dict:
    """Preview or drop history partitions older than retention.

    Destructive execute is refused over the ordinary API. The scheduled
    runner calls with allow_execute=True on the maintenance DB role and
    appends the result to prune_log_path (outside this database).
    """
    if execute and not allow_execute:
        raise DomainError(
            "Destructive prune is not available on the API connection; "
            "run `python -m app.jobs.runner prune --execute` with "
            "MAINTENANCE_DATABASE_URL (approval_maint role)."
        )

    settings = get_settings()
    retention = settings.history_retention_months
    statement = (
        text("SELECT * FROM prune_history_partitions(:retention, true)")
        if execute
        else text("SELECT * FROM preview_history_prune(:retention)")
    )
    result = await session.execute(statement, {"retention": retention})
    rows = [
        {
            "partition_name": row.partition_name,
            "upper_bound": row.upper_bound.isoformat() if row.upper_bound else None,
            "dropped": row.dropped,
        }
        for row in result
    ]
    await session.commit()
    payload = {
        "ran_at": datetime.now(UTC).isoformat(),
        "retention_months": retention,
        "execute": execute,
        "partitions": rows,
    }
    if execute:
        payload["log_path"] = _append_prune_log(payload)
    return payload


async def run_maintenance(session: AsyncSession) -> dict:
    expiry = await expire_stale_requests(session)
    drafts = await cleanup_stale_drafts(session)
    partitions = await ensure_history_partitions(session)
    prune_preview = await prune_history_partitions(
        session, execute=False, allow_execute=False
    )
    return {
        "expiry": expiry,
        "drafts": drafts,
        "history_partitions": partitions,
        "history_prune_preview": prune_preview,
    }
