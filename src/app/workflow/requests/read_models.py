from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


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
    session: AsyncSession,
    *,
    module_slug: str | None = None,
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
