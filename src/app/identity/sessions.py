from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from anyio import to_thread
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.identity.accounts import audit, enabled_user, lock_user, revoke_sessions
from app.identity.credentials import HASH_LIMIT, verify_password
from app.identity.models import (
    AccessRight,
    RefreshToken,
    Role,
    User,
    UserSession,
)
from app.identity.rate_limits import throttle
from app.identity.tokens import (
    AccessClaims,
    invalid_credentials,
    issue_access,
    opaque_token,
    token_hash,
)


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_in: int


def live_session(row: UserSession | None, now: datetime) -> bool:
    return bool(
        row
        and row.revoked_at is None
        and row.expires_at > now
        and row.idle_expires_at > now
    )


async def _issue(
    session: AsyncSession, user: User, row: UserSession, now: datetime
) -> TokenPair:
    # A grant update takes the same role lock exclusively before changing its permissions.
    role = await session.scalar(
        select(Role)
        .where(Role.id == user.role_id)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if role is None:
        raise invalid_credentials()
    codes = await session.scalars(
        select(AccessRight.permission_code).where(AccessRight.role_id == role.id)
    )
    claims = AccessClaims(
        user.id, row.id, role.id, role.grant_version, frozenset(codes)
    )
    expiry = min(row.expires_at, row.idle_expires_at)
    access, expires_in = issue_access(claims, expiry)
    refresh = opaque_token()
    # Avoid a foreign key flush ordering dependency with newly created sessions.
    await session.flush()
    session.add(RefreshToken(token_hash=token_hash(refresh), session_id=row.id))
    return TokenPair(access, expires_in, refresh, int((expiry - now).total_seconds()))


async def login(
    session: AsyncSession, *, identifier: str, password: str, client_ip: str
) -> TokenPair:
    value = identifier.strip().lower()
    column = User.email if "@" in value else User.username
    match = (
        await session.execute(
            select(User.id, User.password_hash).where(column == value)
        )
    ).one_or_none()
    encoded = match.password_hash if match else None
    identity = f"user:{match.id}" if match else f"unknown:{value}"
    # This commits the rate counters and releases the read transaction before Argon2.
    await throttle(session, (f"login:{identity}", 10), (f"login:ip:{client_ip}", 60))
    verified = await to_thread.run_sync(
        verify_password, password, encoded, limiter=HASH_LIMIT
    )
    user = await lock_user(session, match.id) if match and verified else None
    if not enabled_user(user) or user.password_hash != encoded or user.role_id is None:
        audit(session, "login_failed", user_id=user.id if user else None)
        await session.commit()
        raise invalid_credentials()

    settings = get_settings()
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=settings.auth_session_seconds)
    current = UserSession(
        id=uuid4(),
        user_id=user.id,
        expires_at=expires_at,
        idle_expires_at=min(
            expires_at, now + timedelta(seconds=settings.auth_idle_seconds)
        ),
    )
    session.add(current)
    pair = await _issue(session, user, current, now)
    audit(session, "login", user_id=user.id)
    await session.commit()
    return pair


async def refresh(session: AsyncSession, token: str) -> TokenPair:
    digest = token_hash(token)
    match = (
        await session.execute(
            select(UserSession.id, UserSession.user_id)
            .join(RefreshToken, RefreshToken.session_id == UserSession.id)
            .where(RefreshToken.token_hash == digest)
        )
    ).one_or_none()
    if match is None:
        raise invalid_credentials()

    user = await lock_user(session, match.user_id)
    current = await session.scalar(
        select(UserSession)
        .where(UserSession.id == match.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    previous = await session.get(RefreshToken, digest, populate_existing=True)
    now = datetime.now(UTC)
    if not enabled_user(user) or not live_session(current, now) or previous is None:
        raise invalid_credentials()
    if previous.consumed_at is not None:
        current.revoked_at = now
        audit(session, "refresh_reuse", user_id=user.id)
        await session.commit()
        raise invalid_credentials()

    previous.consumed_at = now
    current.idle_expires_at = min(
        current.expires_at, now + timedelta(seconds=get_settings().auth_idle_seconds)
    )
    pair = await _issue(session, user, current, now)
    await session.commit()
    return pair


async def logout(
    session: AsyncSession, user_id: int, *, session_id: UUID | None = None
) -> None:
    await lock_user(session, user_id)
    await revoke_sessions(session, user_id, session_id=session_id)
    audit(session, "logout" if session_id else "logout_all", user_id=user_id)
    await session.commit()


async def logout_by_refresh(session: AsyncSession, token: str) -> None:
    digest = token_hash(token)
    match = (
        await session.execute(
            select(UserSession.id, UserSession.user_id)
            .join(RefreshToken, RefreshToken.session_id == UserSession.id)
            .where(RefreshToken.token_hash == digest)
        )
    ).one_or_none()
    if match is None:
        return
    await lock_user(session, match.user_id)
    current = await session.get(RefreshToken, digest, populate_existing=True)
    if current is not None and current.consumed_at is None:
        await revoke_sessions(session, match.user_id, session_id=match.id)
        audit(session, "logout", user_id=match.user_id)
        await session.commit()
