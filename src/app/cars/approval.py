from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.models import Car
from app.workflow.requests.models import ApprovalRequest


async def assess_approval_target(
    session: AsyncSession, request: ApprovalRequest
) -> tuple[str, str | None]:
    """Return ('ok', None) or ('expired'|'conflicted', reason)."""
    if request.request_type == "create":
        taken = await session.scalar(
            select(Car.id).where(
                func.normalize_plate(Car.number_plate) == request.unique_key,
                Car.deleted_at.is_(None),
            )
        )
        if taken is not None:
            return "conflicted", "Number plate already exists"
        return "ok", None

    car = await session.scalar(
        select(Car)
        .where(Car.id == request.record_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if car is None:
        return "expired", "target no longer exists"
    if request.request_type == "restore" and car.deleted_at is None:
        return "expired", "target is no longer deleted"
    if request.request_type in {"update", "delete"} and car.deleted_at is not None:
        return "expired", "target was deleted"
    if car.row_version != request.base_record_version:
        return "conflicted", "the record changed since the draft was opened"

    if request.request_type in {"update", "restore"}:
        taken = await session.scalar(
            select(Car.id).where(
                func.normalize_plate(Car.number_plate) == request.unique_key,
                Car.deleted_at.is_(None),
                Car.id != request.record_id,
            )
        )
        if taken is not None:
            return "conflicted", "Number plate already exists"
    return "ok", None
