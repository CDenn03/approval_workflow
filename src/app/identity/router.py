from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AccessCredentials, Actor, get_actor
from app.core.config import get_settings
from app.core.database import get_db
from app.errors import DomainError, raise_http
from app.identity import admin, service
from app.identity.models import AccessRight, PermissionCode, Role
from app.identity.schemas import (
    CredentialResponse,
    GrantReplace,
    LoginBody,
    PasswordBody,
    ProvisionUser,
    RefreshBody,
    RoleCreate,
    TokenResponse,
    UserChange,
)
from app.identity.tokens import invalid_credentials
from app.models.user import User
from app.permissions import Permission

auth_router = APIRouter(prefix="/auth", tags=["authentication"])
admin_router = APIRouter(prefix="/identity", tags=["identity administration"])
_COOKIE = "__Secure-approval-refresh"
Database = Annotated[AsyncSession, Depends(get_db)]
AuthenticatedActor = Annotated[Actor, Depends(get_actor)]


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _require_browser_origin(request: Request) -> None:
    expected = get_settings().auth_browser_origin
    if not expected or request.headers.get("Origin") != expected:
        raise DomainError("Browser session origin is not allowed", status_code=403)


def _token_response(
    response: Response, pair: service.TokenPair, *, cookie: bool
) -> TokenResponse:
    response.headers["Cache-Control"] = "no-store"
    if cookie:
        response.set_cookie(
            _COOKIE,
            pair.refresh_token,
            max_age=pair.refresh_expires_in,
            path="/auth",
            secure=True,
            httponly=True,
            samesite="strict",
        )
    return TokenResponse(
        access_token=pair.access_token,
        expires_in=pair.expires_in,
        refresh_token=None if cookie else pair.refresh_token,
        refresh_expires_in=pair.refresh_expires_in,
    )


def _read_refresh(request: Request, body: RefreshBody | None) -> tuple[str, bool]:
    if body and body.refresh_token:
        return body.refresh_token.get_secret_value(), False
    token = request.cookies.get(_COOKIE)
    if not token or len(token) != 43:
        raise invalid_credentials()
    _require_browser_origin(request)
    return token, True


@auth_router.post("/login", response_model_exclude_none=True)
async def login(
    body: LoginBody,
    request: Request,
    response: Response,
    session: Database,
) -> TokenResponse:
    try:
        if body.use_cookie:
            _require_browser_origin(request)
        pair = await service.login(
            session,
            identifier=body.identifier,
            password=body.password.get_secret_value(),
            client_ip=_client_ip(request),
        )
        return _token_response(response, pair, cookie=body.use_cookie)
    except DomainError as error:
        raise_http(error)


@auth_router.post("/refresh", response_model_exclude_none=True)
async def refresh(
    request: Request,
    response: Response,
    session: Database,
    body: RefreshBody | None = None,
) -> TokenResponse:
    try:
        token, cookie = _read_refresh(request, body)
        pair = await service.refresh(session, token)
        return _token_response(response, pair, cookie=cookie)
    except DomainError as error:
        raise_http(error)


@auth_router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    session: Database,
    credentials: AccessCredentials,
    body: RefreshBody | None = None,
) -> None:
    if credentials is not None:
        actor = await get_actor(credentials, session)
        await service.logout(session, actor.id, session_id=actor.session_id)
        response.delete_cookie(
            _COOKIE, path="/auth", secure=True, httponly=True, samesite="strict"
        )
        return
    try:
        token, cookie = _read_refresh(request, body)
        await service.logout_by_refresh(session, token)
        if cookie:
            response.delete_cookie(
                _COOKIE, path="/auth", secure=True, httponly=True, samesite="strict"
            )
    except DomainError as error:
        raise_http(error)


@auth_router.post("/logout-all", status_code=204)
async def logout_all(
    response: Response,
    actor: AuthenticatedActor,
    session: Database,
) -> None:
    await service.logout(session, actor.id)
    response.delete_cookie(
        _COOKIE, path="/auth", secure=True, httponly=True, samesite="strict"
    )


@auth_router.post("/activate", status_code=204)
async def activate(
    body: PasswordBody,
    request: Request,
    session: Database,
) -> None:
    try:
        await service.set_password(
            session,
            token=body.token.get_secret_value(),
            password=body.password.get_secret_value(),
            purpose="activate",
            client_ip=_client_ip(request),
        )
    except DomainError as error:
        raise_http(error)


@auth_router.post("/reset-password", status_code=204)
async def reset_password(
    body: PasswordBody,
    request: Request,
    session: Database,
) -> None:
    try:
        await service.set_password(
            session,
            token=body.token.get_secret_value(),
            password=body.password.get_secret_value(),
            purpose="reset",
            client_ip=_client_ip(request),
        )
    except DomainError as error:
        raise_http(error)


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
        user = await admin.require_user(session, user_id)
        if user.username is None:
            raise DomainError(
                "Provision this user before changing access", status_code=409
            )
        if body.role_id is not None and body.role_id != user.role_id:
            await admin.require_role(session, body.role_id)
            user.role_id = body.role_id
            await service.revoke_sessions(session, user.id)
            service.audit(
                session, "user_role_changed", user_id=user.id, actor_id=actor.id
            )
        if body.is_enabled is not None:
            if body.is_enabled and user.password_hash is None:
                raise DomainError(
                    "User must activate their credentials first", status_code=409
                )
            user.is_enabled = body.is_enabled
            if not user.is_enabled:
                await service.revoke_sessions(session, user.id)
                await service.invalidate_credentials(session, user.id)
            service.audit(
                session,
                "user_enabled" if user.is_enabled else "user_disabled",
                user_id=user.id,
                actor_id=actor.id,
            )
        await session.commit()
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
        user = await admin.require_user(session, user_id)
        if user.username is None or (
            user.password_hash is not None and not user.is_enabled
        ):
            raise DomainError(
                "User is unavailable for credential issuance", status_code=409
            )
        purpose = "reset" if user.password_hash else "activate"
        token = await service.issue_credential_token(session, user, actor_id=actor.id)
        await session.commit()
        response.headers["Cache-Control"] = "no-store"
        return CredentialResponse(user_id=user.id, token=token, purpose=purpose)
    except DomainError as error:
        raise_http(error)
