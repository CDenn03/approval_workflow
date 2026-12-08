from __future__ import annotations

from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.identity.permissions import Permission
from app.jobs import service as jobs_service
from tests.conftest import auth_headers


def _admin(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["stranger"],
        Permission.JOBS_RUN,
        Permission.REQUEST_SUBMIT,
        Permission.REQUEST_VIEW,
    )


def _owner(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["owner"],
        Permission.REQUEST_SUBMIT,
        Permission.REQUEST_VIEW,
    )


@pytest.mark.asyncio
async def test_approval_history_is_partitioned(session: AsyncSession) -> None:
    relkind = await session.scalar(
        text("SELECT relkind FROM pg_class WHERE relname = 'approval_history'")
    )
    assert relkind == "p"

    partition_count = await session.scalar(
        text(
            """
            SELECT count(*) FROM pg_inherits i
            JOIN pg_class p ON p.oid = i.inhparent
            WHERE p.relname = 'approval_history'
            """
        )
    )
    assert partition_count is not None and partition_count >= 4


@pytest.mark.asyncio
async def test_ensure_and_prune_history_jobs(
    client: AsyncClient,
    session: AsyncSession,
    users: dict[str, int],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_path = tmp_path / "prune.jsonl"
    monkeypatch.setenv("PRUNE_LOG_PATH", str(log_path))
    monkeypatch.setenv("HISTORY_PARTITION_MONTHS_AHEAD", "4")
    get_settings.cache_clear()

    created = await client.post(
        "/requests",
        headers=_owner(users),
        json={
            "module_slug": "cars",
            "request_type": "create",
            "payload": {
                "number_plate": "KDP 900A",
                "manufacturer": "Toyota",
                "make": "Corolla",
                "status": "active",
            },
        },
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]

    await session.execute(text("SELECT ensure_history_partition('2015-01-01'::date)"))
    await session.execute(
        text(
            """
            INSERT INTO approval_history (
                approval_request_id, action, from_status, to_status,
                request_revision_count, acted_by_id, acted_on
            ) VALUES (
                :request_id, 'expired', 'pending', 'expired',
                1, NULL, timestamptz '2015-01-15 12:00:00+00'
            )
            """
        ),
        {"request_id": request_id},
    )
    await session.commit()

    await session.execute(text("SET ROLE approval_app"))
    ensured = await client.post(
        "/jobs/ensure-history-partitions", headers=_admin(users)
    )
    assert ensured.status_code == 200, ensured.text
    body = ensured.json()
    assert body["months_ahead"] == 4
    assert len(body["partitions"]) == 5
    assert await session.scalar(text(
        "SELECT has_function_privilege("
        "'public.prune_history_partitions(integer, boolean)', 'EXECUTE')"
    )) is False

    dry = await client.post("/jobs/prune-history", headers=_admin(users))
    assert dry.status_code == 200, dry.text
    assert dry.json()["execute"] is False
    assert any(
        row["partition_name"] == "approval_history_2015_01" and row["dropped"] is False
        for row in dry.json()["partitions"]
    )

    # API must not drop partitions even if execute=true is passed.
    refused = await client.post(
        "/jobs/prune-history?execute=true", headers=_admin(users)
    )
    assert refused.status_code == 200, refused.text
    assert refused.json()["execute"] is False
    still = await session.scalar(
        text("SELECT count(*) FROM pg_class WHERE relname = 'approval_history_2015_01'")
    )
    assert still == 1

    # Privileged runner path (maintenance connection in deploy) may execute
    # and append an external log line.
    await session.execute(text("SET ROLE approval_maint"))
    executed = await jobs_service.prune_history_partitions(
        session,
        execute=True,
        allow_execute=True,
    )
    assert executed["execute"] is True
    assert any(
        row["partition_name"] == "approval_history_2015_01" and row["dropped"] is True
        for row in executed["partitions"]
    )
    assert log_path.exists()
    assert "approval_history_2015_01" in log_path.read_text(encoding="utf-8")

    gone = await session.scalar(
        text("SELECT count(*) FROM pg_class WHERE relname = 'approval_history_2015_01'")
    )
    assert gone == 0

    await session.execute(text("RESET ROLE"))
    history = await client.get(
        f"/requests/{request_id}/history", headers=_owner(users)
    )
    assert history.status_code == 200
    assert any(row["action"] == "submitted" for row in history.json())
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_maintenance_includes_partition_ensure_and_prune_preview(
    client: AsyncClient, users: dict[str, int]
) -> None:
    response = await client.post("/jobs/maintenance", headers=_admin(users))
    assert response.status_code == 200, response.text
    body = response.json()
    assert "history_partitions" in body
    assert "history_prune_preview" in body
    assert body["history_prune_preview"]["execute"] is False
