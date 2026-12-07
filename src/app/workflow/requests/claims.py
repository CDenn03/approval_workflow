from __future__ import annotations

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.identity.actor import Actor
from app.modules.policy import module_slug_for
from app.workflow.access import require_decide_step
from app.workflow.requests.helpers import (
    current_step_key,
)
from app.workflow.requests.models import (
    ApprovalRequest,
)


def require_requester(actor: Actor, request: ApprovalRequest) -> None:
    if actor.id != request.requested_by_id:
        raise DomainError(
            "Only the requester may perform this action",
            status_code=status.HTTP_403_FORBIDDEN,
        )


async def lock_claimed_request(
    session: AsyncSession,
    *,
    request_id: int,
    expected_revision: int,
    expected_step: int,
) -> ApprovalRequest:
    request = await session.scalar(
        select(ApprovalRequest)
        .where(ApprovalRequest.id == request_id)
        .with_for_update()
    )
    if (
        request is None
        or request.status != "pending"
        or request.request_revision_count != expected_revision
        or request.current_step != expected_step
    ):
        raise DomainError(
            "Request claim failed",
            status_code=status.HTTP_409_CONFLICT,
        )
    return request


async def require_reviewer(
    session: AsyncSession, actor: Actor, request: ApprovalRequest
) -> None:
    if actor.id == request.requested_by_id:
        raise DomainError(
            "Requesters may not decide their own request",
            status_code=status.HTTP_403_FORBIDDEN,
        )
    slug = await module_slug_for(session, request.module_id)
    require_decide_step(actor, slug, current_step_key(request))
