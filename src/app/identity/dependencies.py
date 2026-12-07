from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.errors import DomainError
from app.identity.actor import Actor
from app.identity.models import Role, User, UserSession
from app.identity.permissions import Permission
from app.identity.tokens import read_access

_bearer = HTTPBearer(auto_error=False)
AccessCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


def unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail="Invalid or expired access token",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_actor(
    credentials: AccessCredentials,
    session: Annotated[AsyncSession, Depends(get_db)],
) -> Actor:
    if credentials is None:
        raise unauthorized()
    try:
        claims = read_access(credentials.credentials)
    except DomainError as error:
        raise unauthorized() from error
    name = await session.scalar(
        select(User.name)
        .join(Role, Role.id == User.role_id)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            User.id == claims.user_id,
            User.is_enabled.is_(True),
            User.deleted_at.is_(None),
            User.password_hash.is_not(None),
            Role.id == claims.role_id,
            Role.grant_version == claims.grant_version,
            UserSession.id == claims.session_id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > func.now(),
            UserSession.idle_expires_at > func.now(),
        )
    )
    if name is None:
        raise unauthorized()

    known = frozenset(
        permission for permission in Permission if permission in claims.permissions
    )
    return Actor(
        claims.user_id, name, known, claims.permissions - known, claims.session_id
    )
