from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.handler import CarsModuleHandler
from app.identity.actor import Actor
from app.workflow.requests.models import ApprovalRequest
from app.workflow.submission import submit_approval_request


async def submit_cars_request(
    session: AsyncSession,
    actor: Actor,
    *,
    request_type: str,
    record_id: int | None,
    payload: dict[str, Any] | None,
    request_reason: str | None,
) -> ApprovalRequest:
    return await submit_approval_request(
        session,
        actor,
        module_slug=CarsModuleHandler.slug,
        request_type=request_type,
        record_id=record_id,
        payload=payload,
        request_reason=request_reason,
    )
