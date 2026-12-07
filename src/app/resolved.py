from __future__ import annotations

from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ApprovalRequest, Module, User
from app.requests.helpers import current_step_name, is_last_step, is_resubmittable


async def user_name_map(session: AsyncSession, *user_ids: int | None) -> dict[int, str]:
    ids = {uid for uid in user_ids if uid is not None}
    if not ids:
        return {}
    rows = await session.scalars(select(User).where(User.id.in_(ids)))
    return {row.id: row.name for row in rows}


async def module_info(session: AsyncSession, module_id: int) -> tuple[str, str]:
    module = await session.get(Module, module_id)
    if module is None:
        return "unknown", "Unknown"
    return module.slug, module.display_name


async def request_resolved_fields(
    session: AsyncSession, request: ApprovalRequest
) -> dict[str, Any]:
    slug, name = await module_info(session, request.module_id)
    names = await user_name_map(
        session, request.requested_by_id, request.reviewed_by_id
    )
    plan = list(request.step_plan or [])
    return {
        "module_slug": slug,
        "module_name": name,
        "is_resubmittable": is_resubmittable(request),
        "is_last_step": is_last_step(request),
        "total_steps": len(plan),
        "current_step_name": current_step_name(request),
        "requested_by_name": names.get(request.requested_by_id, "Unknown"),
        "reviewed_by_name": (
            names.get(request.reviewed_by_id) if request.reviewed_by_id else None
        ),
    }


async def fetch_history_resolved(
    session: AsyncSession, request_id: int
) -> list[dict[str, Any]]:
    result = await session.execute(
        text(
            """
            SELECT id, approval_request_id, action, from_status, to_status, reason,
                   request_revision_count, step_decision_id, step_number, step_decision,
                   data_snapshot, acted_by_id, acted_by_name, acted_by_is_deleted, acted_on
            FROM approval_history_resolved
            WHERE approval_request_id = :request_id
            ORDER BY acted_on, id
            """
        ),
        {"request_id": request_id},
    )
    return [dict(row._mapping) for row in result]


async def fetch_decisions_resolved(
    session: AsyncSession, request_id: int
) -> list[dict[str, Any]]:
    result = await session.execute(
        text(
            """
            SELECT id, approval_request_id, step_number, request_revision_count,
                   decision, reason, decided_by_id, decided_by_name,
                   decided_by_is_deleted, decided_on, is_current
            FROM step_decisions_resolved
            WHERE approval_request_id = :request_id
            ORDER BY decided_on, id
            """
        ),
        {"request_id": request_id},
    )
    return [dict(row._mapping) for row in result]


async def fetch_comments_resolved(
    session: AsyncSession, request_id: int
) -> list[dict[str, Any]]:
    result = await session.execute(
        text(
            """
            SELECT id, approval_request_id, request_revision_count, comment,
                   created_by_id, created_by_name, created_by_is_deleted, created_on
            FROM comments_resolved
            WHERE approval_request_id = :request_id
            ORDER BY created_on, id
            """
        ),
        {"request_id": request_id},
    )
    return [dict(row._mapping) for row in result]


async def fetch_pending_queue(
    session: AsyncSession, *, module_slug: str | None = None,
    allowed_modules: list[str] | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT id, module_id, module_slug, module_name, record_id, request_type,
               unique_key, status, request_revision_count, current_step,
               current_step_name, total_steps, submitted_on, requested_by_id,
               requested_by_name, request_reason
        FROM pending_requests
    """
    params: dict[str, Any] = {}
    if module_slug:
        sql += " WHERE module_slug = :module_slug"
        params["module_slug"] = module_slug
    if allowed_modules is not None and not module_slug:
        sql += " WHERE module_slug = ANY(CAST(:allowed_modules AS text[]))"
        params["allowed_modules"] = allowed_modules
    sql += " ORDER BY submitted_on, id"
    result = await session.execute(text(sql), params)
    return [dict(row._mapping) for row in result]
