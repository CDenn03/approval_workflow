from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.models import Car
from app.core.errors import DomainError


async def write_car(
    session: AsyncSession,
    *,
    request_type: str,
    module_id: int,
    record_id: int | None,
    base_record_version: int | None,
    payload: dict[str, Any],
    requester_id: int,
    approver_id: int,
    except_request_id: int | None,
    on_guard_miss: str,
) -> int:
    now = datetime.now(UTC)

    if request_type == "create":
        car = Car(
            number_plate=payload["number_plate"],
            manufacturer=payload["manufacturer"],
            make=payload["make"],
            status=payload.get("status", "active"),
            created_by_id=requester_id,
            approved_by_id=approver_id,
            approved_on=now,
        )
        session.add(car)
        await session.flush()
        return car.id

    assert record_id is not None
    assert base_record_version is not None

    if request_type == "update":
        result = await session.execute(
            update(Car)
            .where(
                Car.id == record_id,
                Car.row_version == base_record_version,
                Car.deleted_at.is_(None),
            )
            .values(
                number_plate=payload["number_plate"],
                manufacturer=payload["manufacturer"],
                make=payload["make"],
                status=payload.get("status", "active"),
                row_version=Car.row_version + 1,
                updated_by_id=requester_id,
                updated_on=now,
                approved_by_id=approver_id,
                approved_on=now,
            )
        )
    elif request_type == "delete":
        result = await session.execute(
            update(Car)
            .where(
                Car.id == record_id,
                Car.row_version == base_record_version,
                Car.deleted_at.is_(None),
            )
            .values(
                deleted_at=now,
                deleted_by_id=requester_id,
                row_version=Car.row_version + 1,
                updated_by_id=requester_id,
                updated_on=now,
                approved_by_id=approver_id,
                approved_on=now,
            )
        )
    elif request_type == "restore":
        result = await session.execute(
            update(Car)
            .where(
                Car.id == record_id,
                Car.row_version == base_record_version,
                Car.deleted_at.is_not(None),
            )
            .values(
                deleted_at=None,
                deleted_by_id=None,
                row_version=Car.row_version + 1,
                updated_by_id=requester_id,
                updated_on=now,
                approved_by_id=approver_id,
                approved_on=now,
            )
        )
    else:
        raise DomainError(f"Unsupported request type: {request_type}")

    if result.rowcount != 1:
        if on_guard_miss == "refuse":
            raise DomainError(
                "The record has changed since this draft was opened; rebase the draft"
            )
        raise DomainError("Guarded write matched no rows", status_code=500)

    if request_type in {"delete", "restore"}:
        await session.execute(
            text(
                "SELECT expire_open_requests_for_target("
                ":module_id, :record_id, :expire_updates, :except_id)"
            ),
            {
                "module_id": module_id,
                "record_id": record_id,
                "expire_updates": request_type == "delete",
                "except_id": except_request_id,
            },
        )

    return record_id
