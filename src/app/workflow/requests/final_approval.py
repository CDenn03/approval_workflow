from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.identity.actor import Actor
from app.modules.policy import module_slug_for
from app.workflow.conflicts import LiveUniqueKeyConflict, map_unique_violation
from app.workflow.module_handler import get_handler
from app.workflow.requests.closure import close_without_decision
from app.workflow.requests.models import (
    ApprovalHistory,
    ApprovalRequest,
    ApprovalStepDecision,
)


async def approve_last_step(
    session: AsyncSession,
    request: ApprovalRequest,
    actor: Actor,
    reason: str | None,
) -> None:
    now = datetime.now(UTC)
    handler = get_handler(await module_slug_for(session, request.module_id))
    outcome, outcome_reason = await handler.assess_approval_target(session, request)
    if outcome in {"expired", "conflicted"}:
        await close_without_decision(
            session,
            request,
            status_value=outcome,
            action=outcome,
            reason=outcome_reason,
            actor_id=actor.id,
            copy_draft=outcome == "conflicted",
        )
        return

    # Decision + record write share one savepoint so a plate race rolls
    # both back together (append-only forbids deleting the decision).
    decision: ApprovalStepDecision | None = None
    record_id: int | None = None
    try:
        async with session.begin_nested():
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
            record_id = await handler.apply_request_write(
                session, request=request, approver_id=actor.id
            )
    except IntegrityError as error:
        mapped = map_unique_violation(error)
        if isinstance(mapped, LiveUniqueKeyConflict):
            await close_without_decision(
                session,
                request,
                status_value="conflicted",
                action="conflicted",
                reason=mapped.message,
                actor_id=actor.id,
                copy_draft=True,
            )
            return
        raise

    assert decision is not None and record_id is not None
    request.status = "approved"
    request.record_id = record_id
    request.reviewed_by_id = actor.id
    request.reviewed_on = now
    if reason is not None:
        request.decision_reason = reason
    session.add(
        ApprovalHistory(
            approval_request_id=request.id,
            action="approved",
            from_status="pending",
            to_status="approved",
            reason=reason,
            request_revision_count=request.request_revision_count,
            step_decision_id=decision.id,
            data_snapshot=request.new_data,
            acted_by_id=actor.id,
        )
    )
