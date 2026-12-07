from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.identity.models import (
    IdentityAudit,
    User,
    UserSession,
)


def audit(
    session: AsyncSession,
    event: str,
    *,
    user_id: int | None = None,
    actor_id: int | None = None,
    detail: str | None = None,
) -> None:
    session.add(
        IdentityAudit(event=event, user_id=user_id, actor_id=actor_id, detail=detail)
    )


async def lock_user(session: AsyncSession, user_id: int) -> User | None:
    return await session.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def enabled_user(user: User | None) -> bool:
    return bool(
        user and user.is_enabled and user.deleted_at is None and user.password_hash
    )


async def revoke_sessions(
    session: AsyncSession, user_id: int, *, session_id: UUID | None = None
) -> None:
    stmt = update(UserSession).where(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
    )
    if session_id is not None:
        stmt = stmt.where(UserSession.id == session_id)
    await session.execute(stmt.values(revoked_at=datetime.now(UTC)))
