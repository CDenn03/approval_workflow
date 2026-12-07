import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID

import jwt
from cryptography.hazmat.primitives.asymmetric.ec import (
    SECP256R1,
    EllipticCurvePrivateKey,
    EllipticCurvePublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    load_pem_private_key,
    load_pem_public_key,
)

from app.core.config import get_settings
from app.core.errors import DomainError

ACCESS_TYPE = "at+jwt"
_KEY_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")


@dataclass(frozen=True, slots=True)
class AccessClaims:
    user_id: int
    session_id: UUID
    role_id: int
    grant_version: int
    permissions: frozenset[str]


def invalid_credentials() -> DomainError:
    return DomainError("Invalid or expired credentials", status_code=401)


def opaque_token() -> str:
    return token_urlsafe(32)


def token_hash(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def issue_access(claims: AccessClaims, session_expires_at: datetime) -> tuple[str, int]:
    settings = get_settings()
    kid = settings.auth_signing_kid
    try:
        key = load_pem_private_key(
            (settings.auth_key_dir / f"{kid}.key.pem").read_bytes(), password=None
        )
        if not isinstance(key, EllipticCurvePrivateKey) or not isinstance(
            key.curve, SECP256R1
        ):
            raise TypeError("Expected a P-256 private key")
    except (OSError, ValueError, TypeError) as error:
        raise DomainError("Token signing is unavailable", status_code=503) from error

    now = datetime.now(UTC)
    expiry = min(
        now + timedelta(seconds=settings.auth_access_seconds), session_expires_at
    )
    if int(expiry.timestamp()) <= int(now.timestamp()):
        raise invalid_credentials()
    token = jwt.encode(
        {
            "sub": str(claims.user_id),
            "iss": settings.auth_issuer,
            "aud": settings.auth_audience,
            "iat": now,
            "exp": expiry,
            "sid": str(claims.session_id),
            "role_id": claims.role_id,
            "grant_version": claims.grant_version,
            "permissions": sorted(claims.permissions),
        },
        key,
        algorithm="ES256",
        headers={"kid": kid, "typ": ACCESS_TYPE},
    )
    return token, int(expiry.timestamp()) - int(now.timestamp())


def read_access(token: str) -> AccessClaims:
    settings = get_settings()
    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if (
            header.get("typ") != ACCESS_TYPE
            or not isinstance(kid, str)
            or not _KEY_ID.fullmatch(kid)
        ):
            raise ValueError("Invalid access token header")
        key = load_pem_public_key(
            (settings.auth_key_dir / f"{kid}.pub.pem").read_bytes()
        )
        if not isinstance(key, EllipticCurvePublicKey) or not isinstance(
            key.curve, SECP256R1
        ):
            raise TypeError("Expected a P-256 public key")
        data = jwt.decode(
            token,
            key,
            algorithms=["ES256"],
            issuer=settings.auth_issuer,
            audience=settings.auth_audience,
            options={
                "require": [
                    "sub",
                    "iss",
                    "aud",
                    "iat",
                    "exp",
                    "sid",
                    "role_id",
                    "grant_version",
                    "permissions",
                ],
                "strict_aud": True,
            },
        )
        permissions = data["permissions"]
        user_id = int(data["sub"])
        if (
            not 0 < user_id < 2**63
            or type(data["role_id"]) is not int
            or not 0 < data["role_id"] < 2**63
            or type(data["grant_version"]) is not int
            or not 0 < data["grant_version"] < 2**63
            or not isinstance(permissions, list)
            or any(not isinstance(code, str) for code in permissions)
        ):
            raise ValueError("Invalid access token claims")
        return AccessClaims(
            user_id,
            UUID(data["sid"]),
            data["role_id"],
            data["grant_version"],
            frozenset(permissions),
        )
    except (
        jwt.InvalidTokenError,
        OSError,
        ValueError,
        TypeError,
        AttributeError,
    ) as error:
        raise invalid_credentials() from error
