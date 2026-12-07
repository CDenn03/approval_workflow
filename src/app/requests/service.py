from __future__ import annotations

from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor
from app.errors import DomainError
from app.models import (
    ApprovalDraft,
    ApprovalHistory,
    ApprovalRequest,
    ApprovalStepDecision,
    Module,
    Comment,
)
from app.modules.registry import get_handler
from app.payload import assert_payload_size
from app.permissions import Permission
from app.requests.helpers import current_step_key, is_last_step, is_resubmittable
from app.resolved import (
    fetch_comments_resolved,
    fetch_decisions_resolved,
    fetch_history_resolved,
    fetch_pending_queue,
)
from app.submit import (
    create_submitted_request,
    map_unique_violation,
    module_by_slug,
    module_slug_for,
)


def _require_requester(actor: Actor, request: ApprovalRequest) -> None:
    if actor.id != request.requested_by_id:
        raise DomainError(
            "Only the requester may perform this action",
            status_code=status.HTTP_403_FORBIDDEN,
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
        if not actor.can_review_module(slug):
            raise DomainError("Request not found", status_code=status.HTTP_404_NOT_FOUND)
    return request


async def assert_can_view_request(
    session: AsyncSession, actor: Actor, request_id: int
) -> ApprovalRequest:
    return await get_request(session, actor, request_id)


async def list_my_requests(
    session: AsyncSession, actor: Actor, *, status_filter: str | None = None
) -> list[ApprovalRequest]:
    actor.require(Permission.REQUEST_VIEW)
    query = select(ApprovalRequest).where(
        ApprovalRequest.requested_by_id == actor.id
    )
    if status_filter:
        query = query.where(ApprovalRequest.status == status_filter)
    query = query.order_by(ApprovalRequest.submitted_on.desc(), ApprovalRequest.id.desc())
    return list(await session.scalars(query))


async def list_pending_queue(
    session: AsyncSession, actor: Actor, *, module_slug: str | None = None
) -> list[dict]:
    actor.require(Permission.REQUEST_VIEW)
    allowed_modules = None
    if not actor.can_view_all_requests():
        slugs = await session.scalars(select(Module.slug))
        allowed_modules = [slug for slug in slugs if actor.can_review_module(slug)]
        if not allowed_modules or (module_slug and module_slug not in allowed_modules):
            raise DomainError("Missing permission to review this queue", status_code=403)
    return await fetch_pending_queue(
        session, module_slug=module_slug, allowed_modules=allowed_modules
    )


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
    actor.require(Permission.REQUEST_SUBMIT)
    actor.require_request_type(module_slug, request_type)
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


async def list_history(
    session: AsyncSession, actor: Actor, request_id: int
) -> list[dict]:
    await assert_can_view_request(session, actor, request_id)
    return await fetch_history_resolved(session, request_id)


async def list_decisions(
    session: AsyncSession, actor: Actor, request_id: int
) -> list[dict]:
    await assert_can_view_request(session, actor, request_id)
    return await fetch_decisions_resolved(session, request_id)


async def list_comments(
    session: AsyncSession, actor: Actor, request_id: int
) -> list[dict]:
    await assert_can_view_request(session, actor, request_id)
    return await fetch_comments_resolved(session, request_id)


async def create_comment(
    session: AsyncSession,
    actor: Actor,
    request_id: int,
    *,
    comment: str,
) -> dict:
    actor.require(Permission.COMMENT_CREATE)
    request = await assert_can_view_request(session, actor, request_id)
    body = comment.strip()
    if not body:
        raise DomainError(
            "Comment must not be empty",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    row = Comment(
        approval_request_id=request.id,
        request_revision_count=request.request_revision_count,
        comment=body,
        created_by_id=actor.id,
    )
    session.add(row)
    await session.commit()
    comments = await fetch_comments_resolved(session, request_id)
    created = next(c for c in comments if c["id"] == row.id)
    return created


async def _lock_claimed_request(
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


async def _require_reviewer(session: AsyncSession, actor: Actor, request: ApprovalRequest) -> None:
    if actor.id == request.requested_by_id:
        raise DomainError(
            "Requesters may not decide their own request",
            status_code=status.HTTP_403_FORBIDDEN,
        )
    slug = await module_slug_for(session, request.module_id)
    actor.require_decide_step(slug, current_step_key(request))


async def _copy_to_draft(session: AsyncSession, request: ApprovalRequest) -> None:
    session.add(
        ApprovalDraft(
            module_id=request.module_id,
            owner_id=request.requested_by_id,
            request_type=request.request_type,
            record_id=request.record_id,
            base_record_version=request.base_record_version,
            old_data=request.old_data,
            new_data=request.new_data,
            payload_schema_version=request.payload_schema_version,
            request_reason=request.request_reason,
            source_request_id=request.id,
        )
    )


async def _close_without_decision(
    session: AsyncSession,
    request: ApprovalRequest,
    *,
    status_value: str,
    action: str,
    reason: str | None,
    actor_id: int | None,
    copy_draft: bool,
) -> None:
    from_status = request.status
    request.status = status_value
    if reason is not None:
        request.decision_reason = reason
    session.add(
        ApprovalHistory(
            approval_request_id=request.id,
            action=action,
            from_status=from_status,
            to_status=status_value,
            reason=reason,
            request_revision_count=request.request_revision_count,
            acted_by_id=actor_id,
        )
    )
    if copy_draft:
        await _copy_to_draft(session, request)


async def _approve_intermediate_step(
    session: AsyncSession,
    request: ApprovalRequest,
    actor: Actor,
    reason: str | None,
) -> ApprovalRequest:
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
    await session.commit()
    return await session.get(ApprovalRequest, request.id)


async def _approve_last_step(
    session: AsyncSession,
    request: ApprovalRequest,
    actor: Actor,
    reason: str | None,
) -> ApprovalRequest:
    now = datetime.now(UTC)
    handler = get_handler(await module_slug_for(session, request.module_id))
    outcome, outcome_reason = await handler.assess_approval_target(session, request)
    if outcome == "expired":
        await _close_without_decision(
            session,
            request,
            status_value="expired",
            action="expired",
            reason=outcome_reason,
            actor_id=actor.id,
            copy_draft=False,
        )
        await session.commit()
        return await session.get(ApprovalRequest, request.id)
    if outcome == "conflicted":
        await _close_without_decision(
            session,
            request,
            status_value="conflicted",
            action="conflicted",
            reason=outcome_reason,
            actor_id=actor.id,
            copy_draft=True,
        )
        await session.commit()
        return await session.get(ApprovalRequest, request.id)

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
        if mapped is not None and "plate" in mapped.message.lower():
            await _close_without_decision(
                session,
                request,
                status_value="conflicted",
                action="conflicted",
                reason="Number plate already exists",
                actor_id=actor.id,
                copy_draft=True,
            )
            await session.commit()
            return await session.get(ApprovalRequest, request.id)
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
    await session.commit()
    return await session.get(ApprovalRequest, request.id)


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
        request = await _lock_claimed_request(
            session,
            request_id=request_id,
            expected_revision=request_revision_count,
            expected_step=current_step,
        )
        await _require_reviewer(session, actor, request)
        if is_last_step(request):
            loaded = await _approve_last_step(session, request, actor, reason)
        else:
            loaded = await _approve_intermediate_step(session, request, actor, reason)
    except DomainError:
        await session.rollback()
        raise
    except IntegrityError as error:
        await session.rollback()
        mapped = map_unique_violation(error)
        if mapped is not None:
            raise mapped from error
        raise

    if loaded is None:
        raise DomainError("Request not found after approve", status_code=500)
    return loaded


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
        request = await _lock_claimed_request(
            session,
            request_id=request_id,
            expected_revision=request_revision_count,
            expected_step=current_step,
        )
        await _require_reviewer(session, actor, request)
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

    loaded = await session.get(ApprovalRequest, request_id)
    if loaded is None:
        raise DomainError("Request not found after reject", status_code=500)
    return loaded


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
            raise DomainError("Request not found", status_code=status.HTTP_404_NOT_FOUND)
        _require_requester(actor, request)
        if request.status != "pending":
            raise DomainError(
                "Request claim failed",
                status_code=status.HTTP_409_CONFLICT,
            )
        await _close_without_decision(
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
            raise DomainError("Request not found", status_code=status.HTTP_404_NOT_FOUND)
        _require_requester(actor, request)
        if not is_resubmittable(request):
            raise DomainError(
                "Request claim failed",
                status_code=status.HTTP_409_CONFLICT,
            )

        slug = await module_slug_for(session, request.module_id)
        actor.require_request_type(slug, request.request_type)
        handler = get_handler(slug)
        outcome, outcome_reason = await handler.assess_approval_target(session, request)
        if outcome in {"expired", "conflicted"}:
            await _close_without_decision(
                session,
                request,
                status_value=outcome,
                action=outcome,
                reason=outcome_reason,
                actor_id=actor.id,
                copy_draft=outcome == "conflicted",
            )
            await session.commit()
            loaded = await session.get(ApprovalRequest, request_id)
            if loaded is None:
                raise DomainError("Request not found after resubmit", status_code=500)
            return loaded

        from sqlalchemy import func

        step_plan = await session.scalar(
            select(func.resolve_step_plan(request.module_id))
        )
        if step_plan is None:
            step_plan = []

        request.request_revision_count += 1
        request.current_step = 1
        request.step_plan = step_plan
        request.submitted_on = datetime.now(UTC)

        # Policy turned approval off: empty plan has no final step, so
        # finish here (write record + approved) instead of leaving a
        # stuck pending request.
        if len(step_plan) == 0:
            try:
                async with session.begin_nested():
                    record_id = await handler.apply_request_write(
                        session, request=request, approver_id=actor.id
                    )
            except IntegrityError as error:
                mapped = map_unique_violation(error)
                if mapped is not None and "plate" in mapped.message.lower():
                    await _close_without_decision(
                        session,
                        request,
                        status_value="conflicted",
                        action="conflicted",
                        reason="Number plate already exists",
                        actor_id=actor.id,
                        copy_draft=True,
                    )
                    await session.commit()
                    loaded = await session.get(ApprovalRequest, request_id)
                    if loaded is None:
                        raise DomainError(
                            "Request not found after resubmit", status_code=500
                        )
                    return loaded
                raise

            now = datetime.now(UTC)
            request.status = "approved"
            request.record_id = record_id
            request.reviewed_by_id = actor.id
            request.reviewed_on = now
            session.add(
                ApprovalHistory(
                    approval_request_id=request.id,
                    action="resubmitted",
                    from_status="rejected",
                    to_status="approved",
                    request_revision_count=request.request_revision_count,
                    data_snapshot=request.new_data,
                    acted_by_id=actor.id,
                )
            )
            await session.commit()
        else:
            request.status = "pending"
            session.add(
                ApprovalHistory(
                    approval_request_id=request.id,
                    action="resubmitted",
                    from_status="rejected",
                    to_status="pending",
                    request_revision_count=request.request_revision_count,
                    data_snapshot=request.new_data,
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
        raise DomainError("Request not found after resubmit", status_code=500)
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
            raise DomainError("Request not found", status_code=status.HTTP_404_NOT_FOUND)
        _require_requester(actor, request)
        if not is_resubmittable(request):
            raise DomainError(
                "Request claim failed",
                status_code=status.HTTP_409_CONFLICT,
            )
        await _close_without_decision(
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
            raise DomainError("Request not found", status_code=status.HTTP_404_NOT_FOUND)
        _require_requester(actor, request)
        if not (
            request.status == "pending" or is_resubmittable(request)
        ) or request.request_revision_count != request_revision_count:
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
