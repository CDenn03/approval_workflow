from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.workflow.drafts.models import ApprovalDraft
from app.workflow.requests.models import (
    ApprovalHistory,
    ApprovalRequest,
)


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


async def close_without_decision(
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
