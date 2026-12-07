from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


RequestType = Literal["create", "update", "delete", "restore"]


class OpenDraftRequest(BaseModel):
    module_slug: str = Field(min_length=1)
    request_type: RequestType
    record_id: int | None = None
    payload: dict[str, Any] | None = None
    request_reason: str | None = None


class EditDraftRequest(BaseModel):
    new_data: dict[str, Any] | None = None
    request_reason: str | None = None


class CollaboratorCreateRequest(BaseModel):
    user_id: int


class CollaboratorResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    added_by_id: int
    added_on: datetime


class DraftResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    module_id: int
    module_slug: str
    owner_id: int
    request_type: RequestType
    record_id: int | None
    base_record_version: int | None
    old_data: dict[str, Any] | None
    new_data: dict[str, Any]
    payload_schema_version: int
    request_reason: str | None
    source_request_id: int | None
    created_on: datetime
    updated_on: datetime
    collaborators: list[CollaboratorResponse] = Field(default_factory=list)
