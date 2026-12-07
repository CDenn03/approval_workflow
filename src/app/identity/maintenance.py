from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.identity.models import (
    AuthRateLimit,
    CredentialToken,
    UserSession,
)


async def cleanup_auth_state(session: AsyncSession) -> dict[str, int]:
    now = datetime.now(UTC)
    expired_sessions = await session.execute(
        delete(UserSession).where(UserSession.expires_at <= now)
    )
    expired_credentials = await session.execute(
        delete(CredentialToken).where(CredentialToken.expires_at <= now)
    )
    rate_buckets = await session.execute(
        delete(AuthRateLimit).where(AuthRateLimit.reset_at <= now)
    )
    await session.commit()
    return {
        "sessions": expired_sessions.rowcount,
        "credentials": expired_credentials.rowcount,
        "rate_buckets": rate_buckets.rowcount,
    }
