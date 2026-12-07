from __future__ import annotations

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.identity.actor import Actor
from app.identity.permissions import Permission
from app.modules.policy import module_slug_for
from app.workflow.conflicts import map_unique_violation
from app.workflow.module_handler import get_handler
from app.workflow.payload import assert_payload_size
from app.workflow.requests.claims import require_requester
from app.workflow.requests.closure import close_without_decision
from app.workflow.requests.helpers import (
    is_resubmittable,
)
from app.workflow.requests.models import (
    ApprovalHistory,
    ApprovalRequest,
)


async def withdraw_request(
    session: AsyncSession, actor: Actor, request_id: int
) -> ApprovalRequest:
    actor.require(Permission.REQUEST_WITHDRAW)
    try:
        request = await session.scalar(
            select(ApprovalRequest)
            .where(ApprovalRequest.id == request_id)
            .with_for_update()
        )
        if request is None:
            raise DomainError(
                "Request not found", status_code=status.HTTP_404_NOT_FOUND
            )
        require_requester(actor, request)
        if request.status != "pending":
            raise DomainError(
                "Request claim failed",
                status_code=status.HTTP_409_CONFLICT,
            )
        await close_without_decision(
            session,
            request,
            status_value="withdrawn",
            action="withdrawn",
            reason=None,
            actor_id=actor.id,
            copy_draft=True,
        )
        await session.commit()
    except DomainError:
        await session.rollback()
        raise

    loaded = await session.get(ApprovalRequest, request_id)
    if loaded is None:
        raise DomainError("Request not found after withdraw", status_code=500)
    return loaded


async def discard_request(
    session: AsyncSession, actor: Actor, request_id: int
) -> ApprovalRequest:
    actor.require(Permission.REQUEST_DISCARD)
    try:
        request = await session.scalar(
            select(ApprovalRequest)
            .where(ApprovalRequest.id == request_id)
            .with_for_update()
        )
        if request is None:
            raise DomainError(
                "Request not found", status_code=status.HTTP_404_NOT_FOUND
            )
        require_requester(actor, request)
        if not is_resubmittable(request):
            raise DomainError(
                "Request claim failed",
                status_code=status.HTTP_409_CONFLICT,
            )
        await close_without_decision(
            session,
            request,
            status_value="discarded",
            action="discarded",
            reason=None,
            actor_id=actor.id,
            copy_draft=False,
        )
        await session.commit()
    except DomainError:
        await session.rollback()
        raise

    loaded = await session.get(ApprovalRequest, request_id)
    if loaded is None:
        raise DomainError("Request not found after discard", status_code=500)
    return loaded


async def edit_request(
    session: AsyncSession,
    actor: Actor,
    request_id: int,
    *,
    request_revision_count: int,
    payload: dict | None,
    request_reason: str | None,
) -> ApprovalRequest:
    actor.require(Permission.REQUEST_EDIT)
    try:
        request = await session.scalar(
            select(ApprovalRequest)
            .where(ApprovalRequest.id == request_id)
            .with_for_update()
        )
        if request is None:
            raise DomainError(
                "Request not found", status_code=status.HTTP_404_NOT_FOUND
            )
        require_requester(actor, request)
        if (
            not (request.status == "pending" or is_resubmittable(request))
            or request.request_revision_count != request_revision_count
        ):
            raise DomainError(
                "Request claim failed",
                status_code=status.HTTP_409_CONFLICT,
            )

        if request.request_type in {"delete", "restore"} and payload is not None:
            raise DomainError("A delete or restore carries no edits")

        handler = get_handler(await module_slug_for(session, request.module_id))
        new_data = {**request.new_data, **(payload or {})}
        assert_payload_size(new_data)
        if request.request_type in {"create", "update"}:
            handler.validate_payload(new_data, request.request_type)
            unique_key = await handler.unique_key(session, new_data)
            await handler.assert_unique_key_free(
                session,
                unique_key=unique_key,
                request_type=request.request_type,
                record_id=request.record_id,
            )
        else:
            unique_key = request.unique_key

        from_status = request.status
        request.new_data = new_data
        request.unique_key = unique_key
        if request_reason is not None:
            request.request_reason = request_reason
        request.request_revision_count += 1
        request.current_step = 1
        session.add(
            ApprovalHistory(
                approval_request_id=request.id,
                action="edited",
                from_status=from_status,
                to_status=from_status,
                request_revision_count=request.request_revision_count,
                data_snapshot=new_data,
                acted_by_id=actor.id,
            )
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

    loaded = await session.get(ApprovalRequest, request_id)
    if loaded is None:
        raise DomainError("Request not found after edit", status_code=500)
    return loaded
