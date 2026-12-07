from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import case
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.identity.models import (
    AuthRateLimit,
)
from app.identity.tokens import (
    token_hash,
)

_RATE_WINDOW = timedelta(minutes=15)


async def throttle(session: AsyncSession, *limits: tuple[str, int]) -> None:
    now = datetime.now(UTC)
    allowed = True
    for label, limit in sorted(limits):
        stmt = insert(AuthRateLimit).values(
            bucket=token_hash(label), reset_at=now + _RATE_WINDOW, attempts=1
        )
        expired = AuthRateLimit.reset_at <= now
        attempts = await session.scalar(
            stmt.on_conflict_do_update(
                index_elements=[AuthRateLimit.bucket],
                set_={
                    "reset_at": case(
                        (expired, stmt.excluded.reset_at), else_=AuthRateLimit.reset_at
                    ),
                    "attempts": case((expired, 1), else_=AuthRateLimit.attempts + 1),
                },
            ).returning(AuthRateLimit.attempts)
        )
        allowed = allowed and attempts is not None and attempts <= limit
    await session.commit()
    if not allowed:
        raise DomainError(
            "Too many authentication attempts. Try again later.", status_code=429
        )
