from typing import Annotated, Literal

from pydantic import BaseModel, EmailStr, Field, SecretStr, StringConstraints

Username = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, pattern=r"^[a-z0-9][a-z0-9_.-]{2,63}$"
    ),
]
RoleCode = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{1,63}$")]
RawToken = Annotated[SecretStr, Field(min_length=43, max_length=128)]


class LoginBody(BaseModel):
    identifier: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=256)
    use_cookie: bool = False


class RefreshBody(BaseModel):
    refresh_token: RawToken | None = None


class PasswordBody(BaseModel):
    token: RawToken
    password: SecretStr = Field(min_length=15, max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    expires_in: int
    token_type: Literal["bearer"] = "bearer"
    refresh_token: str | None = None
    refresh_expires_in: int


class ProvisionUser(BaseModel):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
    ]
    username: Username
    email: EmailStr | None = None
    role_id: int = Field(gt=0)
    existing_user_id: int | None = Field(default=None, gt=0)


class UserChange(BaseModel):
    role_id: int | None = Field(default=None, gt=0)
    is_enabled: bool | None = None


class RoleCreate(BaseModel):
    code: RoleCode


class GrantReplace(BaseModel):
    permissions: set[str] = Field(max_length=500)


class CredentialResponse(BaseModel):
    user_id: int
    token: str
    purpose: Literal["activate", "reset"]
