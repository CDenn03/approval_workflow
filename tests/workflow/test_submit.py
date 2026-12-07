from __future__ import annotations

from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.models import Car
from app.identity.permissions import Permission
from app.modules.models import Module
from app.workflow.drafts.models import ApprovalDraft
from app.workflow.requests.models import ApprovalRequest
from tests.conftest import auth_headers


def _create_payload(plate: str) -> dict:
    return {
        "module_slug": "cars",
        "request_type": "create",
        "payload": {
            "number_plate": plate,
            "manufacturer": "Toyota",
            "make": "Corolla",
            "status": "active",
        },
    }


@pytest.mark.asyncio
async def test_submit_create_pending(
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    headers = auth_headers(
        users["owner"], Permission.DRAFT_MANAGE, Permission.REQUEST_SUBMIT
    )
    opened = await client.post("/drafts", headers=headers, json=_create_payload("KDA 100A"))
    assert opened.status_code == 201, opened.text
    draft_id = opened.json()["id"]

    submitted = await client.post(f"/drafts/{draft_id}/submit", headers=headers)
    assert submitted.status_code == 201, submitted.text
    body = submitted.json()
    assert body["status"] == "pending"
    assert body["unique_key"] == "KDA100A"
    assert body["request_revision_count"] == 1
    assert body["current_step"] == 1
    assert body["step_plan"][0] == {"step": 1, "name": "Supervisor", "permission_key": "step_10"}

    assert body["rejection_limit"] == 3
    assert body["record_id"] is None

    missing = await client.get(f"/drafts/{draft_id}", headers=headers)
    assert missing.status_code == 404

    request = await session.get(ApprovalRequest, body["id"])
    assert request is not None
    assert request.status == "pending"


@pytest.mark.asyncio
async def test_submit_requires_owner(
    client: AsyncClient, users: dict[str, int]
) -> None:
    owner_headers = auth_headers(
        users["owner"], Permission.DRAFT_MANAGE, Permission.REQUEST_SUBMIT
    )
    opened = await client.post(
        "/drafts", headers=owner_headers, json=_create_payload("KDA 101B")
    )
    draft_id = opened.json()["id"]
    await client.post(
        f"/drafts/{draft_id}/collaborators",
        headers=owner_headers,
        json={"user_id": users["collaborator"]},
    )

    collab_headers = auth_headers(
        users["collaborator"], Permission.DRAFT_MANAGE, Permission.REQUEST_SUBMIT
    )
    forbidden = await client.post(f"/drafts/{draft_id}/submit", headers=collab_headers)
    assert forbidden.status_code == 403


@pytest.mark.asyncio
async def test_submit_rejects_invalid_payload(
    client: AsyncClient, users: dict[str, int]
) -> None:
    headers = auth_headers(
        users["owner"], Permission.DRAFT_MANAGE, Permission.REQUEST_SUBMIT
    )
    opened = await client.post("/drafts", headers=headers, json=_create_payload("KDA 102C"))
    draft_id = opened.json()["id"]
    await client.patch(
        f"/drafts/{draft_id}",
        headers=headers,
        json={"new_data": {"number_plate": "KDA 102C", "manufacturer": "", "make": "X"}},
    )

    response = await client.post(f"/drafts/{draft_id}/submit", headers=headers)
    assert response.status_code == 422
    assert "manufacturer" in response.json()["detail"]


@pytest.mark.asyncio
async def test_submit_update_checks_version(
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    car = Car(
        number_plate="KDA 103D",
        manufacturer="Nissan",
        make="Note",
        status="active",
        row_version=2,
        created_by_id=users["owner"],
        approved_by_id=users["owner"],
        approved_on=datetime.now(UTC),
    )
    session.add(car)
    await session.commit()
    await session.refresh(car)

    headers = auth_headers(
        users["owner"], Permission.DRAFT_MANAGE, Permission.REQUEST_SUBMIT
    )
    opened = await client.post(
        "/drafts",
        headers=headers,
        json={
            "module_slug": "cars",
            "request_type": "update",
            "record_id": car.id,
            "payload": {"status": "inactive"},
        },
    )
    assert opened.status_code == 201, opened.text
    draft_id = opened.json()["id"]

    await session.execute(
        update(Car).where(Car.id == car.id).values(row_version=Car.row_version + 1)
    )
    await session.commit()

    response = await client.post(f"/drafts/{draft_id}/submit", headers=headers)
    assert response.status_code == 400
    assert "rebase" in response.json()["detail"]
    assert await session.get(ApprovalDraft, draft_id) is not None


@pytest.mark.asyncio
async def test_submit_auto_approves_when_module_allows(
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    module = await session.scalar(select(Module).where(Module.slug == "cars"))
    assert module is not None
    module.requires_approval = False
    await session.commit()
    try:
        headers = auth_headers(
            users["owner"], Permission.DRAFT_MANAGE, Permission.REQUEST_SUBMIT
        )
        opened = await client.post(
            "/drafts", headers=headers, json=_create_payload("KDA 104E")
        )
        draft_id = opened.json()["id"]

        submitted = await client.post(f"/drafts/{draft_id}/submit", headers=headers)
        assert submitted.status_code == 201, submitted.text
        body = submitted.json()
        assert body["status"] == "approved"
        assert body["step_plan"] == []
        assert body["record_id"] is not None
        assert body["reviewed_by_id"] == users["owner"]

        car = await session.get(Car, body["record_id"])
        assert car is not None
        assert car.number_plate == "KDA 104E"
    finally:
        module.requires_approval = True
        await session.commit()
