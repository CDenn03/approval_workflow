from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command
from app.core.config import get_settings
from app.core.database import get_db
from app.identity.models import Role, UserSession
from app.identity.permissions import Permission
from app.identity.tokens import AccessClaims, issue_access
from app.main import app

DEFAULT_DATABASE_URL = "postgresql+psycopg://postgres:postgres@localhost:5432/approval"
DATABASE_URL = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


def _alembic_config() -> Config:
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    cfg = Config(os.path.join(root, "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", DATABASE_URL)
    return cfg


@pytest.fixture(scope="session")
def prepared_database() -> Iterator[str]:
    engine = create_engine(DATABASE_URL, isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        connection.execute(
            text(
                "DROP SCHEMA public CASCADE; "
                "CREATE SCHEMA public; "
                "GRANT ALL ON SCHEMA public TO public;"
            )
        )
    engine.dispose()
    command.upgrade(_alembic_config(), "head")
    yield DATABASE_URL


@pytest_asyncio.fixture
async def session(prepared_database: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(prepared_database)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as db:
        yield db
    await engine.dispose()


@pytest_asyncio.fixture
async def client(
    prepared_database: str, session: AsyncSession
) -> AsyncIterator[AsyncClient]:
    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="https://test") as http:
            yield http
    finally:
        app.dependency_overrides.clear()


@pytest.fixture(scope="session")
def signing_keys(tmp_path_factory):
    directory = tmp_path_factory.mktemp("signing-keys")
    key = ec.generate_private_key(ec.SECP256R1())
    (directory / "test.key.pem").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    (directory / "test.pub.pem").write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    return directory


@pytest.fixture(autouse=True)
def configure_signing(signing_keys, monkeypatch):
    monkeypatch.setenv("AUTH_KEY_DIR", str(signing_keys))
    monkeypatch.setenv("AUTH_SIGNING_KID", "test")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


_test_sessions: dict[int, tuple[UUID, int, int, datetime]] = {}


@pytest_asyncio.fixture
async def users(session: AsyncSession) -> AsyncIterator[dict[str, int]]:
    from app.identity.models import User

    role = Role(code=f"test-{uuid4()}")
    session.add(role)
    await session.flush()
    users = {
        kind: User(
            name=kind.title(),
            username=f"{kind}-{uuid4()}",
            role_id=role.id,
            is_enabled=True,
            password_hash="fixture",
        )
        for kind in ("owner", "collaborator", "stranger")
    }
    session.add_all(users.values())
    await session.flush()
    expiry = datetime.now(UTC) + timedelta(hours=1)
    for user in users.values():
        current = UserSession(
            id=uuid4(),
            user_id=user.id,
            idle_expires_at=expiry,
            expires_at=expiry,
        )
        session.add(current)
        _test_sessions[user.id] = (current.id, role.id, role.grant_version, expiry)
    await session.commit()
    ids = {kind: user.id for kind, user in users.items()}
    try:
        yield ids
    finally:
        for user_id in ids.values():
            _test_sessions.pop(user_id, None)


def auth_headers(user_id: int, *permissions: Permission | str) -> dict[str, str]:
    session_id, role_id, version, expiry = _test_sessions[user_id]
    token, _ = issue_access(
        AccessClaims(
            user_id, session_id, role_id, version, frozenset(map(str, permissions))
        ),
        expiry,
    )
    return {"Authorization": f"Bearer {token}"}
