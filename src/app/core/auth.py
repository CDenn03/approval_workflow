from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models import User
from app.permissions import Permission


@dataclass(frozen=True, slots=True)
class Actor:
    id: int
    name: str
    permissions: frozenset[Permission]

    def require(self, permission: Permission) -> None:
        if permission not in self.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing permission: {permission}",
            )


def _parse_permissions(raw: str | None) -> frozenset[Permission]:
    if not raw:
        return frozenset()
    values: set[Permission] = set()
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        try:
            values.add(Permission(token))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown permission: {token}",
            ) from exc
    return frozenset(values)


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
    return Actor(
        id=user.id,
        name=user.name,
        permissions=_parse_permissions(x_permissions),
    )
