from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.workflow.requests.models import ApprovalRequest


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
        return LiveUniqueKeyConflict("Number plate already exists")
    return None
