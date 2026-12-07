from __future__ import annotations

from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.models import Car
from app.identity.permissions import Permission
from app.modules.models import Module
from tests.conftest import auth_headers


@pytest.mark.asyncio
async def test_open_edit_list_and_discard_create_draft(
    client: AsyncClient, users: dict[str, int]
) -> None:
    owner = users["owner"]
    headers = auth_headers(owner, Permission.DRAFT_MANAGE)

    created = await client.post(
        "/drafts",
        headers=headers,
        json={
            "module_slug": "cars",
            "request_type": "create",
            "payload": {
                "number_plate": "KDA 123A",
                "manufacturer": "Toyota",
                "make": "Corolla",
                "status": "active",
            },
            "request_reason": "new fleet car",
        },
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    assert draft["owner_id"] == owner
    assert draft["module_slug"] == "cars"
    assert draft["request_type"] == "create"
    assert draft["record_id"] is None
    assert draft["new_data"]["number_plate"] == "KDA 123A"

    edited = await client.patch(
        f"/drafts/{draft['id']}",
        headers=headers,
        json={"new_data": {**draft["new_data"], "make": "Camry"}},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["new_data"]["make"] == "Camry"

    listed = await client.get("/drafts", headers=headers)
    assert listed.status_code == 200
    assert any(item["id"] == draft["id"] for item in listed.json())

    discarded = await client.delete(f"/drafts/{draft['id']}", headers=headers)
    assert discarded.status_code == 204

    missing = await client.get(f"/drafts/{draft['id']}", headers=headers)
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_collaborator_can_edit_but_not_discard(
    client: AsyncClient, users: dict[str, int]
) -> None:
    owner_headers = auth_headers(users["owner"], Permission.DRAFT_MANAGE)
    collab_headers = auth_headers(users["collaborator"], Permission.DRAFT_MANAGE)

    created = await client.post(
        "/drafts",
        headers=owner_headers,
        json={
            "module_slug": "cars",
            "request_type": "create",
            "payload": {
                "number_plate": "KDB 1B",
                "manufacturer": "Honda",
                "make": "Fit",
                "status": "active",
            },
        },
    )
    draft_id = created.json()["id"]

    invited = await client.post(
        f"/drafts/{draft_id}/collaborators",
        headers=owner_headers,
        json={"user_id": users["collaborator"]},
    )
    assert invited.status_code == 201, invited.text

    edited = await client.patch(
        f"/drafts/{draft_id}",
        headers=collab_headers,
        json={"request_reason": "collaborator note"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["request_reason"] == "collaborator note"

    forbidden = await client.delete(f"/drafts/{draft_id}", headers=collab_headers)
    assert forbidden.status_code == 403

    stranger = await client.get(
        f"/drafts/{draft_id}",
        headers=auth_headers(users["stranger"], Permission.DRAFT_MANAGE),
    )
    assert stranger.status_code == 404


@pytest.mark.asyncio
async def test_open_update_draft_captures_baseline(
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    car = Car(
        number_plate="KDC 9C",
        manufacturer="Nissan",
        make="Note",
        status="active",
        row_version=3,
        created_by_id=users["owner"],
        approved_by_id=users["owner"],
        approved_on=datetime.now(UTC),
    )
    session.add(car)
    await session.commit()
    await session.refresh(car)

    response = await client.post(
        "/drafts",
        headers=auth_headers(users["owner"], Permission.DRAFT_MANAGE),
        json={
            "module_slug": "cars",
            "request_type": "update",
            "record_id": car.id,
            "payload": {"status": "inactive"},
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["base_record_version"] == 3
    assert body["old_data"] == {
        "number_plate": "KDC 9C",
        "manufacturer": "Nissan",
        "make": "Note",
        "status": "active",
    }
    assert body["new_data"]["status"] == "inactive"


@pytest.mark.asyncio
async def test_permission_required(client: AsyncClient, users: dict[str, int]) -> None:
    response = await client.post(
        "/drafts",
        headers=auth_headers(users["owner"]),
        json={
            "module_slug": "cars",
            "request_type": "create",
            "payload": {
                "number_plate": "KDD 2D",
                "manufacturer": "Mazda",
                "make": "Demio",
                "status": "active",
            },
        },
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_cars_module_seeded(session: AsyncSession) -> None:
    module = await session.scalar(select(Module).where(Module.slug == "cars"))
    assert module is not None
    assert module.requires_approval is True
    assert module.max_rejections == 3
