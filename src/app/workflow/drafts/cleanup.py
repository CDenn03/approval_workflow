from __future__ import annotations

from sqlalchemy import delete, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.workflow.drafts.models import ApprovalDraft


async def cleanup_stale_drafts(session: AsyncSession) -> dict:
    settings = get_settings()
    days = settings.draft_retention_days
    if days is None:
        return {"deleted": [], "retention_days": None, "disabled": True}

    deleted = list(
        await session.scalars(
            delete(ApprovalDraft)
            .where(
                ApprovalDraft.updated_on
                < func.now() - func.make_interval(0, 0, 0, days)
            )
            .returning(ApprovalDraft.id)
        )
    )
    await session.commit()
    return {
        "deleted": deleted,
        "retention_days": days,
        "disabled": False,
    }
