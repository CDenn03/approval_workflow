from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from uuid import UUID, uuid4

from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import case, delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.errors import DomainError
from app.identity.models import (
    AccessRight,
    AuthRateLimit,
    CredentialToken,
    IdentityAudit,
    RefreshToken,
    Role,
    UserSession,
)
from app.identity.tokens import (
    AccessClaims,
    invalid_credentials,
    issue_access,
    opaque_token,
    token_hash,
)
from app.models.user import User

_PASSWORD_HASHER = PasswordHasher()
_HASH_LIMIT = CapacityLimiter(4)
_RATE_WINDOW = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_in: int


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


@lru_cache(maxsize=1)
def dummy_hash() -> str:
    return _PASSWORD_HASHER.hash(opaque_token())


def verify_password(password: str, encoded: str | None) -> bool:
    try:
        return (
            _PASSWORD_HASHER.verify(encoded or dummy_hash(), password)
            and encoded is not None
        )
    except (InvalidHashError, VerificationError):
        return False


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
        verify_password, password, encoded, limiter=_HASH_LIMIT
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


async def revoke_sessions(
    session: AsyncSession, user_id: int, *, session_id: UUID | None = None
) -> None:
    stmt = update(UserSession).where(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
    )
    if session_id is not None:
        stmt = stmt.where(UserSession.id == session_id)
    await session.execute(stmt.values(revoked_at=datetime.now(UTC)))


async def logout(
    session: AsyncSession, user_id: int, *, session_id: UUID | None = None
) -> None:
    await lock_user(session, user_id)
    await revoke_sessions(session, user_id, session_id=session_id)
    audit(session, "logout" if session_id else "logout_all", user_id=user_id)
    await session.commit()


async def issue_credential_token(
    session: AsyncSession, user: User, *, actor_id: int | None = None
) -> str:
    now = datetime.now(UTC)
    await invalidate_credentials(session, user.id)
    raw = opaque_token()
    purpose = "reset" if user.password_hash else "activate"
    lifetime = timedelta(hours=24) if purpose == "activate" else timedelta(minutes=30)
    session.add(
        CredentialToken(
            token_hash=token_hash(raw),
            user_id=user.id,
            purpose=purpose,
            expires_at=now + lifetime,
        )
    )
    audit(session, f"{purpose}_issued", user_id=user.id, actor_id=actor_id)
    return raw


async def invalidate_credentials(session: AsyncSession, user_id: int) -> None:
    await session.execute(
        update(CredentialToken)
        .where(
            CredentialToken.user_id == user_id, CredentialToken.consumed_at.is_(None)
        )
        .values(consumed_at=datetime.now(UTC))
    )


async def set_password(
    session: AsyncSession,
    *,
    token: str,
    password: str,
    purpose: str,
    client_ip: str,
) -> None:
    await throttle(session, (f"credentials:ip:{client_ip}", 30))
    digest = token_hash(token)
    candidate = await session.get(CredentialToken, digest)
    now = datetime.now(UTC)
    if (
        candidate is None
        or candidate.purpose != purpose
        or candidate.consumed_at is not None
        or candidate.expires_at <= now
    ):
        raise invalid_credentials()
    user_id = candidate.user_id
    await session.rollback()
    encoded = await to_thread.run_sync(
        _PASSWORD_HASHER.hash, password, limiter=_HASH_LIMIT
    )
    user = await lock_user(session, user_id)
    credential = await session.get(CredentialToken, digest, populate_existing=True)
    now = datetime.now(UTC)
    if (
        user is None
        or user.deleted_at is not None
        or user.role_id is None
        or credential is None
        or credential.consumed_at is not None
        or credential.expires_at <= now
        or (purpose == "activate" and user.password_hash is not None)
        or (purpose == "reset" and not enabled_user(user))
    ):
        raise invalid_credentials()
    user.password_hash = encoded
    if purpose == "activate":
        user.is_enabled = True
    await invalidate_credentials(session, user.id)
    await revoke_sessions(session, user.id)
    audit(
        session,
        "password_set" if purpose == "activate" else "password_reset",
        user_id=user.id,
    )
    await session.commit()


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
