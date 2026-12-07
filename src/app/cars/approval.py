from __future__ import annotations

from typing import Any

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.models import Car
from app.cars.repository import write_car
from app.core.config import get_settings
from app.core.errors import DomainError
from app.workflow.payload import reject_reserved_keys
from app.workflow.requests.models import ApprovalRequest

_REQUIRED_FIELDS = ("number_plate", "manufacturer", "make")
_VALID_STATUSES = frozenset({"active", "inactive"})


def car_payload(car: Car) -> dict[str, Any]:
    return {
        "number_plate": car.number_plate,
        "manufacturer": car.manufacturer,
        "make": car.make,
        "status": car.status,
    }


def validate_car_payload(payload: dict[str, Any]) -> None:
    reject_reserved_keys(payload)
    for field in _REQUIRED_FIELDS:
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip():
            raise DomainError(
                f"Invalid payload: {field} is required",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
    car_status = payload.get("status", "active")
    if not isinstance(car_status, str) or car_status not in _VALID_STATUSES:
        raise DomainError(
            "Invalid payload: status must be active or inactive",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )


class CarsModuleHandler:
    slug = "cars"

    @property
    def payload_schema_version(self) -> int:
        return get_settings().cars_payload_schema_version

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

    async def unique_key(self, session: AsyncSession, new_data: dict[str, Any]) -> str:
        plate = new_data.get("number_plate")
        if not isinstance(plate, str) or not plate.strip():
            raise DomainError(
                "Invalid payload: number_plate is required",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        key = await session.scalar(select(func.normalize_plate(plate)))
        if not key:
            raise DomainError(
                "Invalid payload: number_plate is required",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        return key

    def validate_payload(self, new_data: dict[str, Any], request_type: str) -> None:
        validate_car_payload(new_data)

    async def lock_and_check_target(
        self,
        session: AsyncSession,
        *,
        request_type: str,
        record_id: int | None,
        base_record_version: int | None,
    ) -> Car | None:
        if request_type == "create":
            return None

        car = await session.scalar(
            select(Car).where(Car.id == record_id).with_for_update()
        )
        if car is None:
            raise DomainError("Record not found", status_code=status.HTTP_404_NOT_FOUND)
        if request_type == "restore" and car.deleted_at is None:
            raise DomainError("Record is not deleted")
        if request_type in {"update", "delete"} and car.deleted_at is not None:
            raise DomainError("Record is deleted")
        if car.row_version != base_record_version:
            raise DomainError(
                "The record has changed since this draft was opened; rebase the draft"
            )
        return car

    async def assert_unique_key_free(
        self,
        session: AsyncSession,
        *,
        unique_key: str,
        request_type: str,
        record_id: int | None,
    ) -> None:
        if request_type not in {"create", "update", "restore"}:
            return
        query = select(Car.id).where(
            func.normalize_plate(Car.number_plate) == unique_key,
            Car.deleted_at.is_(None),
        )
        if record_id is not None:
            query = query.where(Car.id != record_id)
        taken = await session.scalar(query)
        if taken is not None:
            raise DomainError("Number plate already exists")

    async def apply_write(
        self,
        session: AsyncSession,
        *,
        request_type: str,
        module_id: int,
        record_id: int | None,
        base_record_version: int | None,
        new_data: dict[str, Any],
        actor_id: int,
        unique_key: str,
    ) -> int:
        """Apply the change for auto-approve. Returns the car id."""
        del unique_key  # uniqueness already asserted by caller
        return await write_car(
            session,
            request_type=request_type,
            module_id=module_id,
            record_id=record_id,
            base_record_version=base_record_version,
            payload=new_data,
            requester_id=actor_id,
            approver_id=actor_id,
            except_request_id=None,
            on_guard_miss="refuse",
        )

    async def apply_request_write(
        self,
        session: AsyncSession,
        *,
        request: ApprovalRequest,
        approver_id: int,
    ) -> int:
        """Apply the change on last-step approval. Returns the car id."""
        return await write_car(
            session,
            request_type=request.request_type,
            module_id=request.module_id,
            record_id=request.record_id,
            base_record_version=request.base_record_version,
            payload=request.new_data,
            requester_id=request.requested_by_id,
            approver_id=approver_id,
            except_request_id=request.id,
            on_guard_miss="raise_zero",
        )

    async def assess_approval_target(
        self, session: AsyncSession, request: ApprovalRequest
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
            select(Car).where(Car.id == request.record_id).with_for_update()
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
