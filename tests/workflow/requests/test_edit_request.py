from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.identity.permissions import Permission
from tests.conftest import auth_headers


def _owner_headers(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["owner"],
        Permission.DRAFT_MANAGE,
        Permission.REQUEST_SUBMIT,
        Permission.REQUEST_VIEW,
        Permission.REQUEST_EDIT,
    )


def _reviewer_headers(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["collaborator"],
        Permission.REQUEST_VIEW,
        Permission.REQUEST_DECIDE,
    )


async def _submit_create(
    client: AsyncClient, users: dict[str, int], plate: str
) -> dict:
    headers = _owner_headers(users)
    opened = await client.post(
        "/drafts",
        headers=headers,
        json={
            "module_slug": "cars",
            "request_type": "create",
            "payload": {
                "number_plate": plate,
                "manufacturer": "Toyota",
                "make": "Corolla",
                "status": "active",
            },
        },
    )
    assert opened.status_code == 201, opened.text
    submitted = await client.post(
        f"/drafts/{opened.json()['id']}/submit", headers=headers
    )
    assert submitted.status_code == 201, submitted.text
    return submitted.json()


@pytest.mark.asyncio
async def test_edit_pending_request_bumps_revision(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KED 400A")
    edited = await client.patch(
        f"/requests/{request['id']}",
        headers=_owner_headers(users),
        json={
            "request_revision_count": 1,
            "payload": {"make": "Camry"},
            "request_reason": "changed make",
        },
    )
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert body["status"] == "pending"
    assert body["request_revision_count"] == 2
    assert body["current_step"] == 1
    assert body["new_data"]["make"] == "Camry"
    assert body["request_reason"] == "changed make"
    assert body["unique_key"] == "KED400A"


@pytest.mark.asyncio
async def test_edit_open_rejected_stays_rejected(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KED 401B")
    rejected = await client.post(
        f"/requests/{request['id']}/reject",
        headers=_reviewer_headers(users),
        json={"request_revision_count": 1, "current_step": 1, "reason": "fix"},
    )
    assert rejected.status_code == 200

    edited = await client.patch(
        f"/requests/{request['id']}",
        headers=_owner_headers(users),
        json={
            "request_revision_count": 1,
            "payload": {"manufacturer": "Honda"},
        },
    )
    assert edited.status_code == 200, edited.text
    body = edited.json()
    assert body["status"] == "rejected"
    assert body["request_revision_count"] == 2
    assert body["new_data"]["manufacturer"] == "Honda"


@pytest.mark.asyncio
async def test_edit_claim_fails_on_stale_revision(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KED 402C")
    response = await client.patch(
        f"/requests/{request['id']}",
        headers=_owner_headers(users),
        json={"request_revision_count": 99, "payload": {"make": "Yaris"}},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_edit_invalidates_prior_approval_claim(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KED 403D")
    await client.patch(
        f"/requests/{request['id']}",
        headers=_owner_headers(users),
        json={"request_revision_count": 1, "payload": {"make": "Prius"}},
    )
    stale_approve = await client.post(
        f"/requests/{request['id']}/approve",
        headers=_reviewer_headers(users),
        json={"request_revision_count": 1, "current_step": 1},
    )
    assert stale_approve.status_code == 409

    ok = await client.post(
        f"/requests/{request['id']}/approve",
        headers=_reviewer_headers(users),
        json={"request_revision_count": 2, "current_step": 1},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "approved"
