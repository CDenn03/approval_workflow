from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command
from alembic.config import Config
from app.core.database import get_db
from app.main import app
from app.permissions import Permission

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
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def users(session: AsyncSession) -> dict[str, int]:
    from app.models import User

    owner = User(name="Owner")
    collaborator = User(name="Collaborator")
    stranger = User(name="Stranger")
    session.add_all([owner, collaborator, stranger])
    await session.commit()
    await session.refresh(owner)
    await session.refresh(collaborator)
    await session.refresh(stranger)
    return {
        "owner": owner.id,
        "collaborator": collaborator.id,
        "stranger": stranger.id,
    }


def auth_headers(user_id: int, *permissions: Permission) -> dict[str, str]:
    headers = {"X-User-Id": str(user_id)}
    if permissions:
        headers["X-Permissions"] = ",".join(permission.value for permission in permissions)
    return headers
