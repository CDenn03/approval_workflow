from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.errors import DomainError, raise_http
from app.identity import admin
from app.identity.actor import Actor
from app.identity.dependencies import get_actor
from app.identity.models import AccessRight, PermissionCode, Role, User
from app.identity.permissions import Permission
from app.identity.schemas import (
    CredentialResponse,
    GrantReplace,
    ProvisionUser,
    RoleCreate,
    UserChange,
)

admin_router = APIRouter(prefix="/identity", tags=["identity administration"])
Database = Annotated[AsyncSession, Depends(get_db)]
AuthenticatedActor = Annotated[Actor, Depends(get_actor)]


async def _identity_admin(actor: AuthenticatedActor) -> Actor:
    actor.require(Permission.IDENTITY_MANAGE)
    return actor


IdentityAdmin = Annotated[Actor, Depends(_identity_admin)]


def _role_summary(role: Role) -> dict:
    return {"id": role.id, "code": role.code, "grant_version": role.grant_version}


def _user_summary(user: User) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "username": user.username,
        "email": user.email,
        "role_id": user.role_id,
        "is_enabled": user.is_enabled,
    }


@admin_router.get("/permissions")
async def list_permissions(
    _: IdentityAdmin,
    session: Database,
) -> list[str]:
    return list(
        await session.scalars(select(PermissionCode.code).order_by(PermissionCode.code))
    )


@admin_router.get("/roles")
async def list_roles(
    _: IdentityAdmin,
    session: Database,
) -> list[dict]:
    rows = await session.execute(
        select(Role, AccessRight.permission_code)
        .outerjoin(AccessRight, AccessRight.role_id == Role.id)
        .order_by(Role.code, AccessRight.permission_code)
    )
    roles: dict[int, dict] = {}
    for role, code in rows:
        if role.id not in roles:
            roles[role.id] = {**_role_summary(role), "permissions": []}
        if code is not None:
            roles[role.id]["permissions"].append(code)
    return list(roles.values())


@admin_router.post("/roles", status_code=201)
async def create_role(
    body: RoleCreate,
    actor: IdentityAdmin,
    session: Database,
) -> dict:
    try:
        return _role_summary(await admin.create_role(session, body.code, actor.id))
    except DomainError as error:
        raise_http(error)


@admin_router.put("/roles/{role_id}/permissions")
async def replace_grants(
    role_id: int,
    body: GrantReplace,
    actor: IdentityAdmin,
    session: Database,
) -> dict:
    try:
        role = await admin.replace_grants(session, role_id, body.permissions, actor.id)
        return {**_role_summary(role), "permissions": sorted(body.permissions)}
    except DomainError as error:
        raise_http(error)


@admin_router.get("/users")
async def list_users(
    _: IdentityAdmin,
    session: Database,
) -> list[dict]:
    users = await session.scalars(
        select(User).where(User.deleted_at.is_(None)).order_by(User.id)
    )
    return [_user_summary(user) for user in users]


@admin_router.post("/users", status_code=201)
async def provision_user(
    body: ProvisionUser,
    response: Response,
    actor: IdentityAdmin,
    session: Database,
) -> CredentialResponse:
    try:
        user, token = await admin.provision(session, body, actor_id=actor.id)
        response.headers["Cache-Control"] = "no-store"
        return CredentialResponse(user_id=user.id, token=token, purpose="activate")
    except DomainError as error:
        raise_http(error)


@admin_router.patch("/users/{user_id}")
async def change_user(
    user_id: int,
    body: UserChange,
    actor: IdentityAdmin,
    session: Database,
) -> dict:
    try:
        user = await admin.change_user_access(
            session,
            user_id,
            role_id=body.role_id,
            is_enabled=body.is_enabled,
            actor_id=actor.id,
        )
        return _user_summary(user)
    except DomainError as error:
        raise_http(error)


@admin_router.post("/users/{user_id}/credential-token")
async def issue_credential(
    user_id: int,
    response: Response,
    actor: IdentityAdmin,
    session: Database,
) -> CredentialResponse:
    try:
        token, purpose = await admin.issue_user_credential(
            session, user_id, actor_id=actor.id
        )
        response.headers["Cache-Control"] = "no-store"
        return CredentialResponse(user_id=user_id, token=token, purpose=purpose)
    except DomainError as error:
        raise_http(error)
