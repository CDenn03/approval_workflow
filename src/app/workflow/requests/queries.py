from __future__ import annotations

from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.identity.actor import Actor
from app.identity.permissions import Permission
from app.identity.queries import user_name_map
from app.modules.models import Module
from app.modules.policy import module_info, module_slug_for
from app.workflow.access import can_review_module, can_view_all_requests
from app.workflow.requests.helpers import (
    current_step_name,
    is_last_step,
    is_resubmittable,
)
from app.workflow.requests.models import (
    ApprovalRequest,
)
from app.workflow.requests.read_models import (
    fetch_comments_resolved,
    fetch_decisions_resolved,
    fetch_history_resolved,
    fetch_pending_queue,
)


async def get_request(
    session: AsyncSession, actor: Actor, request_id: int
) -> ApprovalRequest:
    actor.require(Permission.REQUEST_VIEW)
    request = await session.get(ApprovalRequest, request_id)
    if request is None:
        raise DomainError("Request not found", status_code=status.HTTP_404_NOT_FOUND)
    if request.requested_by_id != actor.id:
        slug = await module_slug_for(session, request.module_id)
        if not can_review_module(actor, slug):
            raise DomainError(
                "Request not found", status_code=status.HTTP_404_NOT_FOUND
            )
    return request


async def list_my_requests(
    session: AsyncSession, actor: Actor, *, status_filter: str | None = None
) -> list[ApprovalRequest]:
    actor.require(Permission.REQUEST_VIEW)
    query = select(ApprovalRequest).where(ApprovalRequest.requested_by_id == actor.id)
    if status_filter:
        query = query.where(ApprovalRequest.status == status_filter)
    query = query.order_by(
        ApprovalRequest.submitted_on.desc(), ApprovalRequest.id.desc()
    )
    return list(await session.scalars(query))


async def list_pending_queue(
    session: AsyncSession, actor: Actor, *, module_slug: str | None = None
) -> list[dict]:
    actor.require(Permission.REQUEST_VIEW)
    allowed_modules = None
    if not can_view_all_requests(actor):
        slugs = await session.scalars(select(Module.slug))
        allowed_modules = [slug for slug in slugs if can_review_module(actor, slug)]
        if not allowed_modules or (module_slug and module_slug not in allowed_modules):
            raise DomainError(
                "Missing permission to review this queue", status_code=403
            )
    return await fetch_pending_queue(
        session, module_slug=module_slug, allowed_modules=allowed_modules
    )


async def list_history(
    session: AsyncSession, actor: Actor, request_id: int
) -> list[dict]:
    await get_request(session, actor, request_id)
    return await fetch_history_resolved(session, request_id)


async def list_decisions(
    session: AsyncSession, actor: Actor, request_id: int
) -> list[dict]:
    await get_request(session, actor, request_id)
    return await fetch_decisions_resolved(session, request_id)


async def list_comments(
    session: AsyncSession, actor: Actor, request_id: int
) -> list[dict]:
    await get_request(session, actor, request_id)
    return await fetch_comments_resolved(session, request_id)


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
