from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CarResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    number_plate: str
    manufacturer: str
    make: str
    status: Literal["active", "inactive"]
    row_version: int
    created_on: datetime
    updated_on: datetime | None


class CarCreatePayload(BaseModel):
    number_plate: str = Field(min_length=1)
    manufacturer: str = Field(min_length=1)
    make: str = Field(min_length=1)
    status: Literal["active", "inactive"] = "active"


class CarUpdatePayload(BaseModel):
    number_plate: str | None = Field(default=None, min_length=1)
    manufacturer: str | None = Field(default=None, min_length=1)
    make: str | None = Field(default=None, min_length=1)
    status: Literal["active", "inactive"] | None = None


class CarsCreateRequestBody(BaseModel):
    payload: CarCreatePayload
    request_reason: str | None = None


class CarsUpdateRequestBody(BaseModel):
    record_id: int
    payload: CarUpdatePayload
    request_reason: str | None = None


class CarsTargetRequestBody(BaseModel):
    """Delete or restore: no payload edits."""

    record_id: int
    request_reason: str | None = None


class CarsSubmitRequestBody(BaseModel):
    """Generic cars entry that still validates through the cars handler."""

    request_type: Literal["create", "update", "delete", "restore"]
    record_id: int | None = None
    payload: dict[str, Any] | None = None
    request_reason: str | None = None
