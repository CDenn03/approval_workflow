from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.errors import DomainError
from app.identity.models import Role, UserSession
from app.identity.tokens import read_access
from app.models.user import User
from app.permissions import Permission, step_decide_permission

_bearer = HTTPBearer(auto_error=False)
AccessCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]


@dataclass(frozen=True, slots=True)
class Actor:
    id: int
    name: str
    permissions: frozenset[Permission]
    scoped_permissions: frozenset[str]
    session_id: UUID | None = None

    def require(self, permission: Permission) -> None:
        if permission not in self.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing permission: {permission}",
            )

    def can_decide_step(self, module_slug: str, step_key: str) -> bool:
        return (
            Permission.REQUEST_DECIDE in self.permissions
            or step_decide_permission(module_slug, step_key) in self.scoped_permissions
        )

    def require_decide_step(self, module_slug: str, step_key: str) -> None:
        if not self.can_decide_step(module_slug, step_key):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Missing permission for this step",
            )

    def require_request_type(self, module_slug: str, request_type: str) -> None:
        if request_type in {"delete", "restore"}:
            code = f"request.submit.{module_slug}.{request_type}"
            if code not in self.scoped_permissions:
                raise HTTPException(
                    status_code=403, detail=f"Missing permission: {code}"
                )

    def can_review_module(self, module_slug: str) -> bool:
        return self.can_view_all_requests() or (
            f"request.view.{module_slug}" in self.scoped_permissions
            or any(
                code.startswith(f"request.decide.{module_slug}.")
                for code in self.scoped_permissions
            )
        )

    def can_view_all_requests(self) -> bool:
        return bool(
            {Permission.REQUEST_DECIDE, Permission.REQUEST_VIEW_ALL}.intersection(
                self.permissions
            )
        )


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
