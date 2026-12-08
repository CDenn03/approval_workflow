from typing import Any

from fastapi import status

from app.cars.models import Car
from app.core.errors import DomainError
from app.workflow.payload import reject_reserved_keys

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
