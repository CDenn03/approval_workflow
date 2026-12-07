from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import DomainError, raise_http
from app.identity import credentials, sessions
from app.identity.actor import Actor
from app.identity.dependencies import AccessCredentials, get_actor
from app.identity.schemas import (
    LoginBody,
    PasswordBody,
    RefreshBody,
    TokenResponse,
)
from app.identity.tokens import invalid_credentials

router = APIRouter(prefix="/auth", tags=["authentication"])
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
    response: Response, pair: sessions.TokenPair, *, cookie: bool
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


@router.post("/login", response_model_exclude_none=True)
async def login(
    body: LoginBody,
    request: Request,
    response: Response,
    session: Database,
) -> TokenResponse:
    try:
        if body.use_cookie:
            _require_browser_origin(request)
        pair = await sessions.login(
            session,
            identifier=body.identifier,
            password=body.password.get_secret_value(),
            client_ip=_client_ip(request),
        )
        return _token_response(response, pair, cookie=body.use_cookie)
    except DomainError as error:
        raise_http(error)


@router.post("/refresh", response_model_exclude_none=True)
async def refresh(
    request: Request,
    response: Response,
    session: Database,
    body: RefreshBody | None = None,
) -> TokenResponse:
    try:
        token, cookie = _read_refresh(request, body)
        pair = await sessions.refresh(session, token)
        return _token_response(response, pair, cookie=cookie)
    except DomainError as error:
        raise_http(error)


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    session: Database,
    credentials: AccessCredentials,
    body: RefreshBody | None = None,
) -> None:
    if credentials is not None:
        actor = await get_actor(credentials, session)
        await sessions.logout(session, actor.id, session_id=actor.session_id)
        response.delete_cookie(
            _COOKIE, path="/auth", secure=True, httponly=True, samesite="strict"
        )
        return
    try:
        token, cookie = _read_refresh(request, body)
        await sessions.logout_by_refresh(session, token)
        if cookie:
            response.delete_cookie(
                _COOKIE, path="/auth", secure=True, httponly=True, samesite="strict"
            )
    except DomainError as error:
        raise_http(error)


@router.post("/logout-all", status_code=204)
async def logout_all(
    response: Response,
    actor: AuthenticatedActor,
    session: Database,
) -> None:
    await sessions.logout(session, actor.id)
    response.delete_cookie(
        _COOKIE, path="/auth", secure=True, httponly=True, samesite="strict"
    )


@router.post("/activate", status_code=204)
async def activate(
    body: PasswordBody,
    request: Request,
    session: Database,
) -> None:
    try:
        await credentials.set_password(
            session,
            token=body.token.get_secret_value(),
            password=body.password.get_secret_value(),
            purpose="activate",
            client_ip=_client_ip(request),
        )
    except DomainError as error:
        raise_http(error)


@router.post("/reset-password", status_code=204)
async def reset_password(
    body: PasswordBody,
    request: Request,
    session: Database,
) -> None:
    try:
        await credentials.set_password(
            session,
            token=body.token.get_secret_value(),
            password=body.password.get_secret_value(),
            purpose="reset",
            client_ip=_client_ip(request),
        )
    except DomainError as error:
        raise_http(error)
