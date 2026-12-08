from datetime import UTC, datetime
from typing import Any

from sqlalchemy import insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.models import Car
from app.core.errors import DomainError
from app.db.sql import violates_constraint
from app.workflow.conflicts import LiveUniqueKeyConflict


async def list_cars(session: AsyncSession) -> list[Car]:
    cars = await session.scalars(
        select(Car).where(Car.deleted_at.is_(None)).order_by(Car.id)
    )
    return list(cars)


async def get_car(session: AsyncSession, car_id: int) -> Car | None:
    return await session.scalar(
        select(Car).where(Car.id == car_id, Car.deleted_at.is_(None))
    )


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
        statement = (
            insert(Car)
            .values(
                number_plate=payload["number_plate"],
                manufacturer=payload["manufacturer"],
                make=payload["make"],
                status=payload.get("status", "active"),
                created_by_id=requester_id,
                approved_by_id=approver_id,
                approved_on=now,
            )
            .returning(Car.id)
        )
    else:
        assert record_id is not None
        assert base_record_version is not None

        changes = {
            "row_version": Car.row_version + 1,
            "updated_by_id": requester_id,
            "updated_on": now,
            "approved_by_id": approver_id,
            "approved_on": now,
        }
        if request_type == "update":
            changes.update(
                number_plate=payload["number_plate"],
                manufacturer=payload["manufacturer"],
                make=payload["make"],
                status=payload.get("status", "active"),
            )
        elif request_type == "delete":
            changes.update(deleted_at=now, deleted_by_id=requester_id)
        elif request_type == "restore":
            changes.update(deleted_at=None, deleted_by_id=None)
        else:
            raise DomainError(f"Unsupported request type: {request_type}")

        expected_state = (
            Car.deleted_at.is_not(None) if request_type == "restore"
            else Car.deleted_at.is_(None)
        )
        statement = (
            update(Car)
            .where(
                Car.id == record_id,
                Car.row_version == base_record_version,
                expected_state,
            )
            .values(**changes)
            .returning(Car.id)
        )

    try:
        written_id = await session.scalar(statement)
    except IntegrityError as error:
        if violates_constraint(error, "cars_active_plate_uk"):
            raise LiveUniqueKeyConflict("Number plate already exists") from error
        raise

    if written_id is None:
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
                "record_id": written_id,
                "expire_updates": request_type == "delete",
                "except_id": except_request_id,
            },
        )

    return written_id
