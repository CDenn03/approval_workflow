from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ModuleStepBody(BaseModel):
    step_number: int = Field(ge=1)
    name: str = Field(min_length=1)
    permission_key: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,79}$")
    is_active: bool = True


class ModuleUpdateRequest(BaseModel):
    display_name: str | None = None
    requires_approval: bool | None = None
    is_active: bool | None = None
    max_rejections: int | None = Field(default=None, ge=1)
    expire_pending: bool | None = None
    pending_expiry_days: int | None = Field(default=None, ge=1)
    clear_pending_expiry_days: bool = False


class ModuleStepReplaceRequest(BaseModel):
    steps: list[ModuleStepBody]


class ModuleStepResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    module_id: int
    step_number: int
    name: str
    permission_key: str
    is_active: bool


class ModuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    display_name: str
    requires_approval: bool
    is_active: bool
    max_rejections: int
    expire_pending: bool
    pending_expiry_days: int | None
    deleted_at: datetime | None
