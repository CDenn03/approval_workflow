from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor
from app.core.config import get_settings
from app.models import ApprovalDraft, ApprovalHistory, ApprovalRequest
from app.permissions import Permission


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


async def run_maintenance(session: AsyncSession, actor: Actor) -> dict:
    actor.require(Permission.JOBS_RUN)
    expiry = await expire_stale_requests(session, actor)
    drafts = await cleanup_stale_drafts(session, actor)
    return {"expiry": expiry, "drafts": drafts}
