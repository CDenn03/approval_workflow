from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models import User
from app.permissions import Permission, step_decide_permission


@dataclass(frozen=True, slots=True)
class Actor:
    id: int
    name: str
    permissions: frozenset[Permission]
    step_permissions: frozenset[str]

    def require(self, permission: Permission) -> None:
        if permission not in self.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing permission: {permission}",
            )

    def can_decide_step(self, module_slug: str, step_name: str) -> bool:
        if Permission.REQUEST_DECIDE in self.permissions:
            return True
        return step_decide_permission(module_slug, step_name) in self.step_permissions

    def require_decide_step(self, module_slug: str, step_name: str) -> None:
        if not self.can_decide_step(module_slug, step_name):
            token = step_decide_permission(module_slug, step_name)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing permission: {Permission.REQUEST_DECIDE} or {token}",
            )


def _parse_permissions(
    raw: str | None,
) -> tuple[frozenset[Permission], frozenset[str]]:
    if not raw:
        return frozenset(), frozenset()
    values: set[Permission] = set()
    step_values: set[str] = set()
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        if token.startswith("request.decide.") and token.count(".") >= 3:
            # request.decide.<module>.<step...>
            step_values.add(token)
            continue
        try:
            values.add(Permission(token))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown permission: {token}",
            ) from exc
    return frozenset(values), frozenset(step_values)


async def get_actor(
    x_user_id: int = Header(..., alias="X-User-Id"),
    x_permissions: str | None = Header(None, alias="X-Permissions"),
    session: AsyncSession = Depends(get_db),
) -> Actor:
    user = await session.scalar(
        select(User).where(User.id == x_user_id, User.deleted_at.is_(None))
    )
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unknown or deleted user",
        )
    permissions, step_permissions = _parse_permissions(x_permissions)
    return Actor(
        id=user.id,
        name=user.name,
        permissions=permissions,
        step_permissions=step_permissions,
    )
