from __future__ import annotations

from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import DomainError
from app.models import Car

_RESERVED_KEYS = frozenset({"deleted_at", "deleted_by_id"})


def car_payload(car: Car) -> dict[str, Any]:
    return {
        "number_plate": car.number_plate,
        "manufacturer": car.manufacturer,
        "make": car.make,
        "status": car.status,
    }


def reject_reserved_keys(payload: dict[str, Any] | None) -> None:
    if payload is None:
        return
    bad = _RESERVED_KEYS.intersection(payload)
    if bad:
        raise DomainError("A payload may not set deleted_at or deleted_by_id")


class CarsModuleHandler:
    slug = "cars"
    payload_schema_version = 1

    async def open_payload(
        self,
        session: AsyncSession,
        *,
        request_type: str,
        record_id: int | None,
        payload: dict | None,
    ) -> tuple[dict | None, int | None, dict]:
        reject_reserved_keys(payload)

        if request_type == "create":
            if payload is None:
                raise DomainError("A create needs a payload")
            return None, None, payload

        if record_id is None:
            raise DomainError("record_id is required for this request type")

        car = await session.scalar(select(Car).where(Car.id == record_id))
        if car is None:
            raise DomainError("Record not found", status_code=status.HTTP_404_NOT_FOUND)

        if request_type in {"update", "delete"} and car.deleted_at is not None:
            raise DomainError("Record is deleted")
        if request_type == "restore" and car.deleted_at is None:
            raise DomainError("Record is not deleted")

        old_data = car_payload(car)
        if request_type == "update":
            new_data = {**old_data, **(payload or {})}
            reject_reserved_keys(new_data)
            return old_data, car.row_version, new_data

        return old_data, car.row_version, old_data
