from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.workflow.requests.models import ApprovalHistory, ApprovalRequest


async def expire_stale_requests(session: AsyncSession) -> dict:
    settings = get_settings()
    default_days = settings.default_pending_expiry_days

    limit = settings.expiry_batch_limit
    candidates = text("SELECT request_id FROM expirable_requests(:days) LIMIT :limit")
    ids = list(
        await session.scalars(candidates, {"days": default_days, "limit": limit})
    )
    expired: list[int] = []

    for request_id in ids:
        request = await session.scalar(
            select(ApprovalRequest)
            .where(ApprovalRequest.id == request_id)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        if request is None:
            continue
        still_stale = await session.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM expirable_requests(:days) WHERE request_id = :id)"
            ),
            {"days": default_days, "id": request_id},
        )
        if not still_stale:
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
