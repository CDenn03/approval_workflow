from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import lru_cache

from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.identity.accounts import audit, enabled_user, lock_user, revoke_sessions
from app.identity.models import (
    CredentialToken,
    User,
)
from app.identity.rate_limits import throttle
from app.identity.tokens import (
    invalid_credentials,
    opaque_token,
    token_hash,
)

_PASSWORD_HASHER = PasswordHasher()
HASH_LIMIT = CapacityLimiter(4)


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
        _PASSWORD_HASHER.hash, password, limiter=HASH_LIMIT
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
