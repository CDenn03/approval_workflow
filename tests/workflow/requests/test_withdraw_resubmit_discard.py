from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.identity.permissions import Permission
from app.workflow.drafts.models import ApprovalDraft
from tests.conftest import auth_headers


def _owner_headers(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["owner"],
        Permission.DRAFT_MANAGE,
        Permission.REQUEST_SUBMIT,
        Permission.REQUEST_VIEW,
        Permission.REQUEST_WITHDRAW,
        Permission.REQUEST_RESUBMIT,
        Permission.REQUEST_DISCARD,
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


async def _reject(client: AsyncClient, users: dict[str, int], request_id: int) -> dict:
    response = await client.post(
        f"/requests/{request_id}/reject",
        headers=_reviewer_headers(users),
        json={"request_revision_count": 1, "current_step": 1, "reason": "fix it"},
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_withdraw_copies_to_draft(
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KWX 300A")
    withdrawn = await client.post(
        f"/requests/{request['id']}/withdraw",
        headers=_owner_headers(users),
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "withdrawn"

    draft = await session.scalar(
        select(ApprovalDraft).where(
            ApprovalDraft.source_request_id == request["id"]
        )
    )
    assert draft is not None
    assert draft.owner_id == users["owner"]
    assert draft.new_data["number_plate"] == "KWX 300A"


@pytest.mark.asyncio
async def test_resubmit_open_rejected_request(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KWX 301B")
    await _reject(client, users, request["id"])

    resubmitted = await client.post(
        f"/requests/{request['id']}/resubmit",
        headers=_owner_headers(users),
    )
    assert resubmitted.status_code == 200, resubmitted.text
    body = resubmitted.json()
    assert body["status"] == "pending"
    assert body["current_step"] == 1
    assert body["request_revision_count"] == 2
    assert body["rejection_count"] == 1


@pytest.mark.asyncio
async def test_discard_open_rejected_request(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KWX 302C")
    await _reject(client, users, request["id"])

    discarded = await client.post(
        f"/requests/{request['id']}/discard",
        headers=_owner_headers(users),
    )
    assert discarded.status_code == 200, discarded.text
    assert discarded.json()["status"] == "discarded"


@pytest.mark.asyncio
async def test_non_requester_cannot_withdraw(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KWX 303D")
    response = await client.post(
        f"/requests/{request['id']}/withdraw",
        headers=auth_headers(
            users["collaborator"],
            Permission.REQUEST_WITHDRAW,
            Permission.REQUEST_VIEW,
        ),
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_cannot_resubmit_pending(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KWX 304E")
    response = await client.post(
        f"/requests/{request['id']}/resubmit",
        headers=_owner_headers(users),
    )
    assert response.status_code == 409
