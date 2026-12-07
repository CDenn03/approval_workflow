from __future__ import annotations

from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.approval import CarsModuleHandler
from app.cars.models import Car
from app.identity.permissions import Permission
from app.workflow.drafts.models import ApprovalDraft
from app.workflow.requests.models import ApprovalRequest
from tests.conftest import auth_headers


def _owner(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["owner"],
        Permission.DRAFT_MANAGE,
        Permission.REQUEST_SUBMIT,
        Permission.REQUEST_VIEW,
        Permission.REQUEST_RESUBMIT,
        Permission.MODULE_CONFIGURE,
    )


def _reviewer(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["collaborator"],
        Permission.REQUEST_VIEW,
        Permission.REQUEST_DECIDE,
    )


@pytest.mark.asyncio
async def test_final_approve_plate_collision_closes_conflicted(
    client: AsyncClient,
    session: AsyncSession,
    users: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Plate taken between assess and write → conflicted + draft, not 500."""
    submitted = await client.post(
        "/requests",
        headers=_owner(users),
        json={
            "module_slug": "cars",
            "request_type": "create",
            "payload": {
                "number_plate": "KDQ 100A",
                "manufacturer": "Toyota",
                "make": "Corolla",
                "status": "active",
            },
        },
    )
    assert submitted.status_code == 201, submitted.text
    request = submitted.json()

    session.add(
        Car(
            number_plate="KDQ 100A",
            manufacturer="Other",
            make="Brand",
            status="active",
            created_by_id=users["stranger"],
            approved_by_id=users["stranger"],
            approved_on=datetime.now(UTC),
        )
    )
    await session.commit()

    async def _ok(self, _session, _request):  # type: ignore[no-untyped-def]
        return "ok", None

    monkeypatch.setattr(CarsModuleHandler, "assess_approval_target", _ok)

    approved = await client.post(
        f"/requests/{request['id']}/approve",
        headers=_reviewer(users),
        json={
            "request_revision_count": request["request_revision_count"],
            "current_step": request["current_step"],
        },
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "conflicted"

    loaded = await session.get(ApprovalRequest, request["id"])
    assert loaded is not None and loaded.status == "conflicted"

    draft = await session.scalar(
        select(ApprovalDraft).where(ApprovalDraft.source_request_id == request["id"])
    )
    assert draft is not None

    decisions = await session.scalar(
        text(
            "SELECT count(*) FROM approval_step_decisions "
            "WHERE approval_request_id = :id"
        ),
        {"id": request["id"]},
    )
    assert decisions == 0


@pytest.mark.asyncio
async def test_resubmit_after_approval_disabled_auto_finishes(
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    submitted = await client.post(
        "/requests",
        headers=_owner(users),
        json={
            "module_slug": "cars",
            "request_type": "create",
            "payload": {
                "number_plate": "KDQ 200B",
                "manufacturer": "Toyota",
                "make": "Corolla",
                "status": "active",
            },
        },
    )
    assert submitted.status_code == 201, submitted.text
    request = submitted.json()

    rejected = await client.post(
        f"/requests/{request['id']}/reject",
        headers=_reviewer(users),
        json={
            "request_revision_count": request["request_revision_count"],
            "current_step": request["current_step"],
            "reason": "fix",
        },
    )
    assert rejected.status_code == 200, rejected.text

    turned_off = await client.patch(
        "/modules/cars",
        headers=_owner(users),
        json={"requires_approval": False},
    )
    assert turned_off.status_code == 200, turned_off.text

    resubmitted = await client.post(
        f"/requests/{request['id']}/resubmit",
        headers=_owner(users),
    )
    assert resubmitted.status_code == 200, resubmitted.text
    body = resubmitted.json()
    assert body["status"] == "approved"
    assert body["step_plan"] == []
    assert body["record_id"] is not None

    car = await session.get(Car, body["record_id"])
    assert car is not None
    assert car.number_plate == "KDQ 200B"

    history = await client.get(
        f"/requests/{request['id']}/history", headers=_owner(users)
    )
    assert any(
        row["action"] == "resubmitted" and row["to_status"] == "approved"
        for row in history.json()
    )

    await client.patch(
        "/modules/cars",
        headers=_owner(users),
        json={"requires_approval": True},
    )
