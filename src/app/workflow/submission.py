from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.identity.actor import Actor
from app.identity.permissions import Permission
from app.modules.models import Module
from app.modules.policy import module_by_slug, submission_snapshot
from app.modules.registry import get_handler
from app.workflow.access import require_request_type
from app.workflow.conflicts import assert_no_pending_conflict, map_unique_violation
from app.workflow.payload import assert_payload_size
from app.workflow.requests.models import ApprovalHistory, ApprovalRequest


async def create_submitted_request(
    session: AsyncSession,
    actor: Actor,
    *,
    module: Module,
    request_type: str,
    record_id: int | None,
    old_data: dict[str, Any] | None,
    new_data: dict[str, Any],
    base_record_version: int | None,
    payload_schema_version: int,
    request_reason: str | None,
) -> ApprovalRequest:
    """Insert a pending or auto-approved request in the caller's transaction."""
    actor.require(Permission.REQUEST_SUBMIT)
    require_request_type(actor, module.slug, request_type)
    assert_payload_size(new_data)
    module, step_plan = await submission_snapshot(session, module.id)

    handler = get_handler(module.slug)
    handler.validate_payload(new_data)
    await handler.lock_and_check_target(
        session,
        request_type=request_type,
        record_id=record_id,
        base_record_version=base_record_version,
    )
    unique_key = await handler.unique_key(session, new_data)
    await handler.assert_unique_key_free(
        session,
        unique_key=unique_key,
        request_type=request_type,
        record_id=record_id,
    )
    await assert_no_pending_conflict(
        session,
        module_id=module.id,
        request_type=request_type,
        record_id=record_id,
        unique_key=unique_key,
    )

    if module.requires_approval:
        request = ApprovalRequest(
            module_id=module.id,
            record_id=record_id,
            request_type=request_type,
            old_data=old_data,
            new_data=new_data,
            payload_schema_version=payload_schema_version,
            base_record_version=base_record_version,
            unique_key=unique_key,
            request_reason=request_reason,
            status="pending",
            rejection_limit=module.max_rejections,
            request_revision_count=1,
            current_step=1,
            step_plan=step_plan,
            requested_by_id=actor.id,
        )
        session.add(request)
        await session.flush()
        session.add(
            ApprovalHistory(
                approval_request_id=request.id,
                action="submitted",
                from_status=None,
                to_status="pending",
                request_revision_count=1,
                data_snapshot=new_data,
                acted_by_id=actor.id,
            )
        )
        return request

    written_id = await handler.apply_write(
        session,
        request_type=request_type,
        module_id=module.id,
        record_id=record_id,
        base_record_version=base_record_version,
        new_data=new_data,
        actor_id=actor.id,
    )
    now = datetime.now(UTC)
    request = ApprovalRequest(
        module_id=module.id,
        record_id=written_id,
        request_type=request_type,
        old_data=old_data,
        new_data=new_data,
        payload_schema_version=payload_schema_version,
        base_record_version=base_record_version,
        unique_key=unique_key,
        request_reason=request_reason,
        status="approved",
        rejection_limit=module.max_rejections,
        request_revision_count=1,
        current_step=1,
        step_plan=[],
        requested_by_id=actor.id,
        reviewed_by_id=actor.id,
        reviewed_on=now,
    )
    session.add(request)
    await session.flush()
    session.add(
        ApprovalHistory(
            approval_request_id=request.id,
            action="auto_approved",
            from_status=None,
            to_status="approved",
            request_revision_count=1,
            data_snapshot=new_data,
            acted_by_id=actor.id,
        )
    )
    return request


async def submit_direct(
    session: AsyncSession,
    actor: Actor,
    *,
    module_slug: str,
    request_type: str,
    record_id: int | None,
    payload: dict | None,
    request_reason: str | None,
) -> ApprovalRequest:
    """Generic submit: opens payload and validates via the module handler."""
    actor.require(Permission.REQUEST_SUBMIT)
    require_request_type(actor, module_slug, request_type)
    assert_payload_size(payload)
    try:
        module = await module_by_slug(session, module_slug)
        handler = get_handler(module.slug)
        old_data, base_version, new_data = await handler.open_payload(
            session,
            request_type=request_type,
            record_id=record_id,
            payload=payload,
        )
        request = await create_submitted_request(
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
        await session.commit()
    except DomainError:
        await session.rollback()
        raise
    except IntegrityError as error:
        await session.rollback()
        mapped = map_unique_violation(error)
        if mapped is not None:
            raise mapped from error
        raise

    loaded = await session.get(ApprovalRequest, request.id)
    if loaded is None:
        raise DomainError("Request not found after submit", status_code=500)
    return loaded
