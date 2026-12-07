from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor
from app.errors import DomainError
from app.models import ApprovalHistory, ApprovalRequest, Module
from app.modules.registry import get_handler
from app.payload import assert_payload_size
from app.permissions import Permission


def require_active_module(module: Module | None) -> Module:
    if module is None or module.deleted_at is not None:
        raise DomainError("Unknown module", status_code=status.HTTP_404_NOT_FOUND)
    if not module.is_active:
        raise DomainError("This module is not accepting requests")
    return module


async def module_by_slug(session: AsyncSession, slug: str) -> Module:
    return require_active_module(
        await session.scalar(select(Module).where(Module.slug == slug))
    )


async def module_slug_for(session: AsyncSession, module_id: int) -> str:
    slug = await session.scalar(select(Module.slug).where(Module.id == module_id))
    if slug is None:
        raise DomainError("Unknown module", status_code=status.HTTP_404_NOT_FOUND)
    return slug


async def assert_no_pending_conflict(
    session: AsyncSession,
    *,
    module_id: int,
    request_type: str,
    record_id: int | None,
    unique_key: str,
) -> None:
    if request_type != "create" and record_id is not None:
        pending_record = await session.scalar(
            select(ApprovalRequest.id).where(
                ApprovalRequest.module_id == module_id,
                ApprovalRequest.record_id == record_id,
                ApprovalRequest.status == "pending",
                ApprovalRequest.request_type.in_(("update", "delete", "restore")),
            )
        )
        if pending_record is not None:
            raise DomainError("A request for this record is awaiting approval")

    pending_key = await session.scalar(
        select(ApprovalRequest.id).where(
            ApprovalRequest.module_id == module_id,
            ApprovalRequest.unique_key == unique_key,
            ApprovalRequest.status == "pending",
        )
    )
    if pending_key is not None:
        raise DomainError("A request for this number plate is awaiting approval")


def map_unique_violation(error: IntegrityError) -> DomainError | None:
    constraint = getattr(getattr(error, "orig", None), "diag", None)
    name = getattr(constraint, "constraint_name", None) if constraint else None
    if name is None:
        message = str(getattr(error, "orig", error))
        if "approval_requests_pending_record_uk" in message:
            name = "approval_requests_pending_record_uk"
        elif "approval_requests_pending_unique_key_uk" in message:
            name = "approval_requests_pending_unique_key_uk"
        elif "cars_active_plate_uk" in message:
            name = "cars_active_plate_uk"
    if name == "approval_requests_pending_record_uk":
        return DomainError("A request for this record is awaiting approval")
    if name == "approval_requests_pending_unique_key_uk":
        return DomainError("A request for this number plate is awaiting approval")
    if name == "cars_active_plate_uk":
        return DomainError("Number plate already exists")
    return None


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
    """Validate and insert a request (pending or auto-approved). Caller owns txn."""
    actor.require(Permission.REQUEST_SUBMIT)
    actor.require_request_type(module.slug, request_type)
    assert_payload_size(new_data)

    handler = get_handler(module.slug)
    handler.validate_payload(new_data, request_type)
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

    snapshot = (await session.execute(
        select(Module, func.resolve_step_plan(Module.id))
        .where(Module.id == module.id)
        .execution_options(populate_existing=True)
    )).one_or_none()
    if snapshot is None:
        raise DomainError("Unknown module", status_code=404)
    module, step_plan = snapshot
    require_active_module(module)

    if module.requires_approval:
        if not step_plan:
            raise DomainError("Approval is enabled without a review plan", status_code=409)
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
        unique_key=unique_key,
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
