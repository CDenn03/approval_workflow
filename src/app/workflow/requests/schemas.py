from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RequestType = Literal["create", "update", "delete", "restore"]
RequestStatus = Literal[
    "pending",
    "approved",
    "rejected",
    "discarded",
    "expired",
    "withdrawn",
    "conflicted",
]


class RequestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    module_id: int
    module_slug: str
    module_name: str
    record_id: int | None
    request_type: RequestType
    old_data: dict[str, Any] | None
    new_data: dict[str, Any]
    payload_schema_version: int
    base_record_version: int | None
    unique_key: str
    request_reason: str | None
    decision_reason: str | None = None
    status: RequestStatus
    rejection_count: int
    rejection_limit: int
    is_resubmittable: bool
    request_revision_count: int
    current_step: int
    is_last_step: bool
    total_steps: int
    current_step_name: str | None
    step_plan: list[Any] = Field(default_factory=list)
    created_on: datetime
    submitted_on: datetime
    updated_on: datetime
    requested_by_id: int
    requested_by_name: str
    reviewed_by_id: int | None
    reviewed_by_name: str | None
    reviewed_on: datetime | None


class SubmitApprovalRequest(BaseModel):
    module_slug: str
    request_type: RequestType
    record_id: int | None = None
    payload: dict[str, Any] | None = None
    request_reason: str | None = None


class DecideRequest(BaseModel):
    request_revision_count: int = Field(ge=1)
    current_step: int = Field(ge=1)
    reason: str | None = None


class EditRequestBody(BaseModel):
    request_revision_count: int = Field(ge=1)
    payload: dict[str, Any] | None = None
    request_reason: str | None = None


class QueueItem(BaseModel):
    id: int
    module_id: int
    module_slug: str
    module_name: str
    record_id: int | None
    request_type: RequestType
    unique_key: str
    status: RequestStatus
    request_revision_count: int
    current_step: int
    current_step_name: str | None
    total_steps: int
    submitted_on: datetime
    requested_by_id: int
    requested_by_name: str
    request_reason: str | None


class HistoryItem(BaseModel):
    id: int
    approval_request_id: int
    action: str
    from_status: str | None
    to_status: str
    reason: str | None
    request_revision_count: int
    step_decision_id: int | None
    step_number: int | None
    step_decision: str | None
    data_snapshot: dict[str, Any] | None
    acted_by_id: int | None
    acted_by_name: str
    acted_by_is_deleted: bool
    acted_on: datetime


class DecisionItem(BaseModel):
    id: int
    approval_request_id: int
    step_number: int
    request_revision_count: int
    decision: str
    reason: str | None
    decided_by_id: int
    decided_by_name: str
    decided_by_is_deleted: bool
    decided_on: datetime
    is_current: bool


class CommentCreateRequest(BaseModel):
    comment: str = Field(min_length=1)


class CommentItem(BaseModel):
    id: int
    approval_request_id: int
    request_revision_count: int
    comment: str
    created_by_id: int
    created_by_name: str
    created_by_is_deleted: bool
    created_on: datetime
