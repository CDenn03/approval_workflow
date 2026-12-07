from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.permissions import Permission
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
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    ensured = await client.post(
        "/jobs/ensure-history-partitions", headers=_admin(users)
    )
    assert ensured.status_code == 200, ensured.text
    body = ensured.json()
    assert body["months_ahead"] == 3
    assert len(body["partitions"]) == 4
    assert all(name.startswith("approval_history_") for name in body["partitions"])

    # Create a request so current-month history exists.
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

    landed = await session.scalar(
        text(
            """
            SELECT count(*) FROM approval_history
            WHERE approval_request_id = :id
              AND tableoid::regclass::text LIKE 'approval_history_%'
            """
        ),
        {"id": request_id},
    )
    assert landed == 1

    # Old partition + row for prune. Retention default is 84 months.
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

    dry = await client.post("/jobs/prune-history", headers=_admin(users))
    assert dry.status_code == 200, dry.text
    dry_body = dry.json()
    assert dry_body["execute"] is False
    assert dry_body["retention_months"] == 84
    assert any(
        row["partition_name"] == "approval_history_2015_01" and row["dropped"] is False
        for row in dry_body["partitions"]
    )

    executed = await client.post(
        "/jobs/prune-history?execute=true", headers=_admin(users)
    )
    assert executed.status_code == 200, executed.text
    exec_body = executed.json()
    assert exec_body["execute"] is True
    assert any(
        row["partition_name"] == "approval_history_2015_01" and row["dropped"] is True
        for row in exec_body["partitions"]
    )

    still_there = await session.scalar(
        text(
            """
            SELECT count(*) FROM pg_class
            WHERE relname = 'approval_history_2015_01'
            """
        )
    )
    assert still_there == 0

    # Current history for the request still readable via resolved view.
    history = await client.get(
        f"/requests/{request_id}/history", headers=_owner(users)
    )
    assert history.status_code == 200
    assert any(row["action"] == "submitted" for row in history.json())
    assert all(row["action"] != "expired" for row in history.json())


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
