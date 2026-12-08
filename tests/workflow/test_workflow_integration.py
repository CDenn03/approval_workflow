from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.models import Car
from app.identity.permissions import Permission
from app.modules.models import Module
from app.modules.registry import validate_module_registry
from app.workflow.drafts.models import ApprovalDraft
from app.workflow.requests.models import ApprovalRequest
from tests.conftest import auth_headers


def _create_body(plate: str) -> dict:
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


def _owner(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["owner"],
        Permission.DRAFT_MANAGE,
        Permission.REQUEST_SUBMIT,
        Permission.REQUEST_VIEW,
        Permission.COMMENT_VIEW,
        Permission.COMMENT_CREATE,
        "request.submit.cars.delete",
        "request.submit.cars.restore",
    )


def _reviewer(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["collaborator"],
        Permission.REQUEST_VIEW,
        Permission.REQUEST_DECIDE,
        Permission.COMMENT_VIEW,
        Permission.COMMENT_CREATE,
    )


def _admin(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["stranger"],
        Permission.MODULE_CONFIGURE,
        Permission.JOBS_RUN,
        Permission.REQUEST_VIEW,
        Permission.REQUEST_DECIDE,
    )


async def _cars_module(session: AsyncSession) -> Module:
    module = await session.scalar(select(Module).where(Module.slug == "cars"))
    assert module is not None
    return module


@pytest.mark.asyncio
async def test_submit_approval_request_creates_pending_request(
    client: AsyncClient, users: dict[str, int]
) -> None:
    response = await client.post(
        "/requests", headers=_owner(users), json=_create_body("KDY 300A")
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "pending"
    assert body["module_name"]
    assert body["requested_by_name"] == "Owner"
    assert body["current_step_name"] == "Supervisor"
    assert body["is_last_step"] is True


@pytest.mark.asyncio
async def test_list_queue_and_history_and_comments(
    client: AsyncClient, users: dict[str, int]
) -> None:
    submitted = await client.post(
        "/requests", headers=_owner(users), json=_create_body("KDY 301B")
    )
    request_id = submitted.json()["id"]

    mine = await client.get("/requests", headers=_owner(users))
    assert mine.status_code == 200
    assert any(row["id"] == request_id for row in mine.json())

    queue = await client.get("/requests/queue", headers=_reviewer(users))
    assert queue.status_code == 200
    assert any(row["id"] == request_id for row in queue.json())

    history = await client.get(
        f"/requests/{request_id}/history", headers=_owner(users)
    )
    assert history.status_code == 200
    assert history.json()[0]["action"] == "submitted"

    comment = await client.post(
        f"/requests/{request_id}/comments",
        headers=_reviewer(users),
        json={"comment": "Looks fine"},
    )
    assert comment.status_code == 201, comment.text
    assert comment.json()["created_by_name"] == "Collaborator"

    listed = await client.get(
        f"/requests/{request_id}/comments",
        headers=_owner(users),
    )
    assert listed.status_code == 200
    assert listed.json()[0]["comment"] == "Looks fine"


@pytest.mark.asyncio
async def test_step_scoped_decide_permission(
    client: AsyncClient, users: dict[str, int]
) -> None:
    submitted = await client.post(
        "/requests", headers=_owner(users), json=_create_body("KDY 302C")
    )
    request = submitted.json()

    step_headers = auth_headers(
        users["collaborator"], Permission.REQUEST_VIEW, "request.decide.cars.step_10",
    )
    approved = await client.post(
        f"/requests/{request['id']}/approve",
        headers=step_headers,
        json={
            "request_revision_count": request["request_revision_count"],
            "current_step": request["current_step"],
        },
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"


@pytest.mark.asyncio
async def test_module_admin_can_only_configure_approval_policy(
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    await session.execute(text("SET ROLE approval_app"))
    submitted = await client.post(
        "/requests", headers=_owner(users), json=_create_body("KDY 303D")
    )
    assert submitted.status_code == 201, submitted.text
    request_id = submitted.json()["id"]

    rejected = await client.patch(
        "/modules/cars",
        headers=_admin(users),
        json={
            "max_rejections": 1,
            "slug": "fleet",
            "display_name": "Fleet cars",
            "is_active": False,
            "deleted_at": datetime.now(UTC).isoformat(),
        },
    )
    assert rejected.status_code == 422, rejected.text
    assert {error["loc"][-1] for error in rejected.json()["detail"]} == {
        "slug", "display_name", "is_active", "deleted_at",
    }

    module = await client.get("/modules/cars", headers=_admin(users))
    assert module.status_code == 200, module.text
    assert module.json()["max_rejections"] == 3

    updated = await client.patch(
        "/modules/cars",
        headers=_admin(users),
        json={"max_rejections": 1},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["max_rejections"] == 1

    steps = await client.put(
        "/modules/cars/steps",
        headers=_admin(users),
        json={
            "steps": [
                {"step_number": 10, "name": "Supervisor"},
                {"step_number": 20, "name": "Finance"},
            ]
        },
    )
    assert steps.status_code == 200, steps.text
    assert len(steps.json()) == 2

    retired = await client.post("/modules/cars/retire", headers=_admin(users))
    assert retired.status_code == 404, retired.text

    request = await session.get(ApprovalRequest, request_id)
    assert request is not None
    assert request.status == "pending"

    allowed = await session.execute(text("""
        SELECT has_column_privilege('public.modules', 'requires_approval', 'UPDATE'),
               has_column_privilege('public.modules', 'slug', 'UPDATE'),
               has_column_privilege('public.modules', 'display_name', 'UPDATE'),
               has_column_privilege('public.modules', 'is_active', 'UPDATE'),
               has_column_privilege('public.modules', 'deleted_at', 'UPDATE'),
               has_table_privilege('public.modules', 'INSERT'),
               has_table_privilege('public.modules', 'DELETE'),
               has_function_privilege(
                   'public.expire_open_requests_for_module(bigint)', 'EXECUTE'
               )
    """))
    assert tuple(allowed.one()) == (True, False, False, False, False, False, False, False)

    module = await _cars_module(session)
    module.max_rejections = 3
    await session.execute(
        text("DELETE FROM module_approval_steps WHERE module_id = :id"),
        {"id": module.id},
    )
    await session.execute(
        text(
            "INSERT INTO module_approval_steps (module_id, step_number, name, is_active) "
            "VALUES (:id, 10, 'Supervisor', true)"
        ),
        {"id": module.id},
    )
    await session.commit()


async def test_module_registry_checks_unretired_rows_and_registered_handlers(
    session: AsyncSession,
) -> None:
    await validate_module_registry(session)

    retired = Module(
        slug="retired_module",
        display_name="Retired",
        is_active=False,
        deleted_at=datetime.now(UTC),
    )
    session.add(retired)
    await session.flush()
    await validate_module_registry(session)

    cars = await _cars_module(session)
    cars.slug = "unregistered_module"
    cars.is_active = False
    await session.flush()
    with pytest.raises(RuntimeError, match=(
        "missing database rows for cars; missing handlers for unregistered_module"
    )):
        await validate_module_registry(session)
    await session.rollback()


@pytest.mark.asyncio
async def test_rejected_final_and_jobs(
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    module = await _cars_module(session)
    module.max_rejections = 1
    await session.commit()

    submitted = await client.post(
        "/requests", headers=_owner(users), json=_create_body("KDY 304E")
    )
    request = submitted.json()
    rejected = await client.post(
        f"/requests/{request['id']}/reject",
        headers=_reviewer(users),
        json={
            "request_revision_count": request["request_revision_count"],
            "current_step": request["current_step"],
            "reason": "no",
        },
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["is_resubmittable"] is False

    history = await client.get(
        f"/requests/{request['id']}/history", headers=_owner(users)
    )
    assert any(row["action"] == "rejected_final" for row in history.json())

    module.max_rejections = 3
    await session.commit()

    stale = await client.post(
        "/requests", headers=_owner(users), json=_create_body("KDY 305F")
    )
    stale_id = stale.json()["id"]
    await session.execute(
        update(ApprovalRequest)
        .where(ApprovalRequest.id == stale_id)
        .values(submitted_on=datetime.now(UTC) - timedelta(days=40))
    )
    await session.commit()

    expiry = await client.post("/jobs/expire-requests", headers=_admin(users))
    assert expiry.status_code == 200, expiry.text
    assert stale_id in expiry.json()["expired"]

    draft = ApprovalDraft(
        module_id=module.id,
        owner_id=users["owner"],
        request_type="create",
        new_data={"number_plate": "OLD", "manufacturer": "X", "make": "Y"},
        payload_schema_version=1,
    )
    session.add(draft)
    await session.commit()
    await session.refresh(draft)
    # touch_updated_on would overwrite a normal UPDATE; disable for fixture age.
    await session.execute(text("ALTER TABLE approval_drafts DISABLE TRIGGER USER"))
    await session.execute(
        update(ApprovalDraft)
        .where(ApprovalDraft.id == draft.id)
        .values(updated_on=datetime.now(UTC) - timedelta(days=40))
    )
    await session.execute(text("ALTER TABLE approval_drafts ENABLE TRIGGER USER"))
    await session.commit()

    cleanup = await client.post("/jobs/cleanup-drafts", headers=_admin(users))
    assert cleanup.status_code == 200, cleanup.text
    assert draft.id in cleanup.json()["deleted"]


@pytest.mark.asyncio
async def test_delete_restore_and_conflict(
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    created = await client.post(
        "/requests", headers=_owner(users), json=_create_body("KDY 306G")
    )
    request = created.json()
    approved = await client.post(
        f"/requests/{request['id']}/approve",
        headers=_reviewer(users),
        json={
            "request_revision_count": request["request_revision_count"],
            "current_step": request["current_step"],
        },
    )
    assert approved.status_code == 200, approved.text
    car_id = approved.json()["record_id"]

    delete_req = await client.post(
        "/requests",
        headers=_owner(users),
        json={
            "module_slug": "cars",
            "request_type": "delete",
            "record_id": car_id,
        },
    )
    assert delete_req.status_code == 201, delete_req.text
    deleted = await client.post(
        f"/requests/{delete_req.json()['id']}/approve",
        headers=_reviewer(users),
        json={
            "request_revision_count": delete_req.json()["request_revision_count"],
            "current_step": delete_req.json()["current_step"],
        },
    )
    assert deleted.status_code == 200, deleted.text
    car = await session.get(Car, car_id)
    assert car is not None and car.deleted_at is not None

    restore_req = await client.post(
        "/requests",
        headers=_owner(users),
        json={
            "module_slug": "cars",
            "request_type": "restore",
            "record_id": car_id,
        },
    )
    assert restore_req.status_code == 201, restore_req.text
    restored = await client.post(
        f"/requests/{restore_req.json()['id']}/approve",
        headers=_reviewer(users),
        json={
            "request_revision_count": restore_req.json()["request_revision_count"],
            "current_step": restore_req.json()["current_step"],
        },
    )
    assert restored.status_code == 200, restored.text
    await session.refresh(car)
    assert car.deleted_at is None

    update_req = await client.post(
        "/requests",
        headers=_owner(users),
        json={
            "module_slug": "cars",
            "request_type": "update",
            "record_id": car_id,
            "payload": {"make": "Camry"},
        },
    )
    assert update_req.status_code == 201, update_req.text
    await session.execute(
        update(Car)
        .where(Car.id == car_id)
        .values(row_version=Car.row_version + 1, make="Highlander")
    )
    await session.commit()

    conflicted = await client.post(
        f"/requests/{update_req.json()['id']}/approve",
        headers=_reviewer(users),
        json={
            "request_revision_count": update_req.json()["request_revision_count"],
            "current_step": update_req.json()["current_step"],
        },
    )
    assert conflicted.status_code == 200, conflicted.text
    assert conflicted.json()["status"] == "conflicted"
    hist = await client.get(
        f"/requests/{update_req.json()['id']}/history", headers=_owner(users)
    )
    assert any(row["action"] == "conflicted" for row in hist.json())
