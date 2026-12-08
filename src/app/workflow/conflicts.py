from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.db.sql import violates_constraint
from app.workflow.requests.models import ApprovalRequest

_PENDING_RECORD = "A request for this record is awaiting approval"
_PENDING_KEY = "A request for this key is awaiting approval"


class LiveUniqueKeyConflict(DomainError):
    pass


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
            raise DomainError(_PENDING_RECORD)

    pending_key = await session.scalar(
        select(ApprovalRequest.id).where(
            ApprovalRequest.module_id == module_id,
            ApprovalRequest.unique_key == unique_key,
            ApprovalRequest.status == "pending",
        )
    )
    if pending_key is not None:
        raise DomainError(_PENDING_KEY)


def map_unique_violation(error: IntegrityError) -> DomainError | None:
    if violates_constraint(error, "approval_requests_pending_record_uk"):
        return DomainError(_PENDING_RECORD)
    if violates_constraint(error, "approval_requests_pending_unique_key_uk"):
        return DomainError(_PENDING_KEY)
    return None
