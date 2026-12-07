from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.identity.permissions import Permission
from app.modules.models import Module, ModuleApprovalStep
from tests.conftest import auth_headers


def _owner_headers(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["owner"], Permission.DRAFT_MANAGE, Permission.REQUEST_SUBMIT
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
async def test_approve_last_step_creates_car(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KDX 200A")
    assert request["status"] == "pending"
    assert request["current_step"] == 1

    approved = await client.post(
        f"/requests/{request['id']}/approve",
        headers=_reviewer_headers(users),
        json={
            "request_revision_count": request["request_revision_count"],
            "current_step": request["current_step"],
            "reason": "looks good",
        },
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "approved"
    assert body["record_id"] is not None
    assert body["reviewed_by_id"] == users["collaborator"]


@pytest.mark.asyncio
async def test_reject_leaves_request_rejected(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KDX 201B")
    rejected = await client.post(
        f"/requests/{request['id']}/reject",
        headers=_reviewer_headers(users),
        json={
            "request_revision_count": 1,
            "current_step": 1,
            "reason": "bad plate",
        },
    )
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert body["status"] == "rejected"
    assert body["rejection_count"] == 1
    assert body["decision_reason"] == "bad plate"


@pytest.mark.asyncio
async def test_requester_cannot_self_approve(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KDX 202C")
    response = await client.post(
        f"/requests/{request['id']}/approve",
        headers=auth_headers(
            users["owner"],
            Permission.REQUEST_VIEW,
            Permission.REQUEST_DECIDE,
        ),
        json={"request_revision_count": 1, "current_step": 1},
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_claim_fails_on_wrong_revision(
    client: AsyncClient, users: dict[str, int]
) -> None:
    request = await _submit_create(client, users, "KDX 203D")
    response = await client.post(
        f"/requests/{request['id']}/approve",
        headers=_reviewer_headers(users),
        json={"request_revision_count": 99, "current_step": 1},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_intermediate_step_then_final_approve(
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    from sqlalchemy import select

    module = await session.scalar(select(Module).where(Module.slug == "cars"))
    assert module is not None
    finance = ModuleApprovalStep(module_id=module.id, step_number=20, name="Finance")
    session.add(finance)
    await session.commit()
    await session.refresh(finance)
    try:
        request = await _submit_create(client, users, "KDX 205F")
        assert len(request["step_plan"]) == 2

        step1 = await client.post(
            f"/requests/{request['id']}/approve",
            headers=_reviewer_headers(users),
            json={"request_revision_count": 1, "current_step": 1},
        )
        assert step1.status_code == 200, step1.text
        assert step1.json()["status"] == "pending"
        assert step1.json()["current_step"] == 2

        final = await client.post(
            f"/requests/{request['id']}/approve",
            headers=_reviewer_headers(users),
            json={"request_revision_count": 1, "current_step": 2},
        )
        assert final.status_code == 200, final.text
        assert final.json()["status"] == "approved"
        assert final.json()["record_id"] is not None
    finally:
        await session.delete(await session.get(ModuleApprovalStep, finance.id))
        await session.commit()
