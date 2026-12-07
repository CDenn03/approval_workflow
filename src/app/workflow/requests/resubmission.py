from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.identity.actor import Actor
from app.identity.permissions import Permission
from app.modules.policy import module_slug_for
from app.workflow.access import require_request_type
from app.workflow.conflicts import LiveUniqueKeyConflict, map_unique_violation
from app.workflow.module_handler import ModuleHandler, get_handler
from app.workflow.requests.claims import require_requester
from app.workflow.requests.closure import close_without_decision
from app.workflow.requests.helpers import is_resubmittable
from app.workflow.requests.models import ApprovalHistory, ApprovalRequest


async def resubmit_request(
    session: AsyncSession, actor: Actor, request_id: int
) -> ApprovalRequest:
    actor.require(Permission.REQUEST_RESUBMIT)
    try:
        request = await session.scalar(
            select(ApprovalRequest)
            .where(ApprovalRequest.id == request_id)
            .with_for_update()
        )
        if request is None:
            raise DomainError("Request not found", status_code=404)
        require_requester(actor, request)
        if not is_resubmittable(request):
            raise DomainError("Request claim failed", status_code=409)

        slug = await module_slug_for(session, request.module_id)
        require_request_type(actor, slug, request.request_type)
        await _advance_resubmission(session, request, actor, get_handler(slug))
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
    return request


async def _advance_resubmission(
    session: AsyncSession,
    request: ApprovalRequest,
    actor: Actor,
    handler: ModuleHandler,
) -> None:
    outcome, reason = await handler.assess_approval_target(session, request)
    if outcome in {"expired", "conflicted"}:
        await close_without_decision(
            session,
            request,
            status_value=outcome,
            action=outcome,
            reason=reason,
            actor_id=actor.id,
            copy_draft=outcome == "conflicted",
        )
        return

    plan = await session.scalar(select(func.resolve_step_plan(request.module_id)))
    request.request_revision_count += 1
    request.current_step = 1
    request.step_plan = plan or []
    request.submitted_on = datetime.now(UTC)
    if plan:
        request.status = "pending"
    elif not await _auto_approve(session, request, actor, handler):
        return

    session.add(
        ApprovalHistory(
            approval_request_id=request.id,
            action="resubmitted",
            from_status="rejected",
            to_status=request.status,
            request_revision_count=request.request_revision_count,
            data_snapshot=request.new_data,
            acted_by_id=actor.id,
        )
    )


async def _auto_approve(
    session: AsyncSession,
    request: ApprovalRequest,
    actor: Actor,
    handler: ModuleHandler,
) -> bool:
    try:
        async with session.begin_nested():
            record_id = await handler.apply_request_write(
                session, request=request, approver_id=actor.id
            )
    except IntegrityError as error:
        mapped = map_unique_violation(error)
        if not isinstance(mapped, LiveUniqueKeyConflict):
            raise
        await close_without_decision(
            session,
            request,
            status_value="conflicted",
            action="conflicted",
            reason=mapped.message,
            actor_id=actor.id,
            copy_draft=True,
        )
        return False

    request.status = "approved"
    request.record_id = record_id
    request.reviewed_by_id = actor.id
    request.reviewed_on = datetime.now(UTC)
    return True
