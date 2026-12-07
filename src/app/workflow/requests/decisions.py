from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.identity.actor import Actor
from app.workflow.conflicts import map_unique_violation
from app.workflow.requests.claims import lock_claimed_request, require_reviewer
from app.workflow.requests.final_approval import approve_last_step
from app.workflow.requests.helpers import (
    is_last_step,
)
from app.workflow.requests.models import (
    ApprovalHistory,
    ApprovalRequest,
    ApprovalStepDecision,
)


async def _approve_intermediate_step(
    session: AsyncSession,
    request: ApprovalRequest,
    actor: Actor,
    reason: str | None,
) -> None:
    now = datetime.now(UTC)
    decision = ApprovalStepDecision(
        approval_request_id=request.id,
        step_number=request.current_step,
        request_revision_count=request.request_revision_count,
        decision="approved",
        reason=reason,
        decided_by_id=actor.id,
    )
    session.add(decision)
    await session.flush()
    request.current_step += 1
    request.reviewed_by_id = actor.id
    request.reviewed_on = now
    if reason is not None:
        request.decision_reason = reason
    session.add(
        ApprovalHistory(
            approval_request_id=request.id,
            action="step_approved",
            from_status="pending",
            to_status="pending",
            request_revision_count=request.request_revision_count,
            step_decision_id=decision.id,
            data_snapshot=request.new_data,
            acted_by_id=actor.id,
        )
    )


async def approve_request(
    session: AsyncSession,
    actor: Actor,
    request_id: int,
    *,
    request_revision_count: int,
    current_step: int,
    reason: str | None,
) -> ApprovalRequest:
    try:
        request = await lock_claimed_request(
            session,
            request_id=request_id,
            expected_revision=request_revision_count,
            expected_step=current_step,
        )
        await require_reviewer(session, actor, request)
        if is_last_step(request):
            await approve_last_step(session, request, actor, reason)
        else:
            await _approve_intermediate_step(session, request, actor, reason)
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


async def reject_request(
    session: AsyncSession,
    actor: Actor,
    request_id: int,
    *,
    request_revision_count: int,
    current_step: int,
    reason: str | None,
) -> ApprovalRequest:
    try:
        request = await lock_claimed_request(
            session,
            request_id=request_id,
            expected_revision=request_revision_count,
            expected_step=current_step,
        )
        await require_reviewer(session, actor, request)
        now = datetime.now(UTC)

        decision = ApprovalStepDecision(
            approval_request_id=request.id,
            step_number=request.current_step,
            request_revision_count=request.request_revision_count,
            decision="rejected",
            reason=reason,
            decided_by_id=actor.id,
        )
        session.add(decision)
        await session.flush()

        request.rejection_count += 1
        request.status = "rejected"
        request.reviewed_by_id = actor.id
        request.reviewed_on = now
        request.decision_reason = reason
        final = request.rejection_count >= request.rejection_limit
        session.add(
            ApprovalHistory(
                approval_request_id=request.id,
                action="rejected_final" if final else "rejected",
                from_status="pending",
                to_status="rejected",
                reason=reason,
                request_revision_count=request.request_revision_count,
                step_decision_id=decision.id,
                data_snapshot=request.new_data,
                acted_by_id=actor.id,
            )
        )
        await session.commit()
    except DomainError:
        await session.rollback()
        raise

    return request
