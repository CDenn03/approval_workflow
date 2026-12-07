from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor
from app.core.config import get_settings
from app.errors import DomainError
from app.models import ApprovalDraft, ApprovalHistory, ApprovalRequest
from app.permissions import Permission

SYSTEM_JOBS_ACTOR = Actor(
    id=0,
    name="system",
    permissions=frozenset({Permission.JOBS_RUN}),
    scoped_permissions=frozenset(),
)


async def expire_stale_requests(session: AsyncSession, actor: Actor) -> dict:
    actor.require(Permission.JOBS_RUN)
    settings = get_settings()
    default_days = settings.default_pending_expiry_days

    result = await session.execute(
        text("SELECT request_id FROM expirable_requests(:days)"),
        {"days": default_days},
    )
    ids = [row[0] for row in result]
    limit = settings.expiry_batch_limit
    expired: list[int] = []

    for request_id in ids[:limit]:
        request = await session.scalar(
            select(ApprovalRequest)
            .where(ApprovalRequest.id == request_id)
            .with_for_update()
        )
        if request is None:
            continue
        if request.status not in {"pending", "rejected"}:
            continue
        if request.status == "rejected" and request.rejection_count >= request.rejection_limit:
            continue
        from_status = request.status
        request.status = "expired"
        session.add(
            ApprovalHistory(
                approval_request_id=request.id,
                action="expired",
                from_status=from_status,
                to_status="expired",
                reason="time-based expiry",
                request_revision_count=request.request_revision_count,
                acted_by_id=None,
            )
        )
        expired.append(request.id)
        await session.flush()

    await session.commit()
    return {
        "scanned": len(ids),
        "expired": expired,
        "batch_limit": limit,
    }


async def cleanup_stale_drafts(session: AsyncSession, actor: Actor) -> dict:
    actor.require(Permission.JOBS_RUN)
    settings = get_settings()
    days = settings.draft_retention_days
    if days is None:
        return {"deleted": [], "retention_days": None, "disabled": True}

    result = await session.execute(
        text("SELECT draft_id FROM stale_drafts(:days)"),
        {"days": days},
    )
    ids = [row[0] for row in result]
    deleted: list[int] = []
    for draft_id in ids:
        draft = await session.get(ApprovalDraft, draft_id)
        if draft is None:
            continue
        await session.delete(draft)
        deleted.append(draft_id)
    await session.commit()
    return {
        "deleted": deleted,
        "retention_days": days,
        "disabled": False,
    }


async def ensure_history_partitions(session: AsyncSession, actor: Actor) -> dict:
    actor.require(Permission.JOBS_RUN)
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
    actor: Actor,
    *,
    execute: bool = False,
    allow_execute: bool = False,
) -> dict:
    """Preview or drop history partitions older than retention.

    Destructive execute is refused over the ordinary API. The scheduled
    runner calls with allow_execute=True on the maintenance DB role and
    appends the result to prune_log_path (outside this database).
    """
    actor.require(Permission.JOBS_RUN)
    if execute and not allow_execute:
        raise DomainError(
            "Destructive prune is not available on the API connection; "
            "run `python -m app.jobs.runner prune --execute` with "
            "MAINTENANCE_DATABASE_URL (approval_maint role)."
        )

    settings = get_settings()
    retention = settings.history_retention_months
    result = await session.execute(
        text(
            "SELECT partition_name, upper_bound, dropped "
            "FROM prune_history_partitions(:retention, :execute)"
        ),
        {"retention": retention, "execute": execute},
    )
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


async def run_maintenance(session: AsyncSession, actor: Actor) -> dict:
    actor.require(Permission.JOBS_RUN)
    expiry = await expire_stale_requests(session, actor)
    drafts = await cleanup_stale_drafts(session, actor)
    partitions = await ensure_history_partitions(session, actor)
    prune_preview = await prune_history_partitions(
        session, actor, execute=False, allow_execute=False
    )
    return {
        "expiry": expiry,
        "drafts": drafts,
        "history_partitions": partitions,
        "history_prune_preview": prune_preview,
    }
