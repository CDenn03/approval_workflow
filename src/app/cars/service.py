from __future__ import annotations

from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.approval import validate_car_payload
from app.core.errors import DomainError
from app.identity.actor import Actor
from app.modules.policy import module_by_slug
from app.workflow.conflicts import map_unique_violation
from app.workflow.module_handler import get_handler
from app.workflow.payload import assert_payload_size
from app.workflow.requests.models import ApprovalRequest
from app.workflow.submission import submit_validated


async def submit_cars_request(
    session: AsyncSession,
    actor: Actor,
    *,
    request_type: str,
    record_id: int | None,
    payload: dict[str, Any] | None,
    request_reason: str | None,
) -> ApprovalRequest:
    """Validate as the cars module, then submit a trusted payload."""
    assert_payload_size(payload)
    module = await module_by_slug(session, "cars")
    handler = get_handler("cars")

    old_data, base_version, new_data = await handler.open_payload(
        session,
        request_type=request_type,
        record_id=record_id,
        payload=payload,
    )
    # Module owns schema validation. Submit trusts the result.
    if request_type in {"create", "update"}:
        validate_car_payload(new_data)
    else:
        # delete/restore still refuse reserved keys if somehow present
        validate_car_payload(new_data)

    try:
        return await submit_validated(
            session,
            actor,
            module=module,
            request_type=request_type,
            record_id=None if request_type == "create" else record_id,
            old_data=old_data,
            new_data=new_data,
            base_record_version=base_version,
            payload_schema_version=handler.payload_schema_version,
            request_reason=request_reason,
        )
    except IntegrityError as error:
        mapped = map_unique_violation(error)
        if mapped is not None:
            raise mapped from error
        raise
