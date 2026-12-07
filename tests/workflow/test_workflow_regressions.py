import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.identity.permissions import Permission
from app.modules.models import Module
from app.workflow import submission
from app.workflow.drafts.models import ApprovalDraft
from app.workflow.requests.models import ApprovalRequest
from tests.conftest import auth_headers


@pytest.mark.asyncio
async def test_submit_with_policy_change_between_reads(
    client, session, users, monkeypatch
):
    arrived, resume = asyncio.Event(), asyncio.Event()
    read_snapshot = submission.submission_snapshot

    async def pause_before_snapshot(*args, **kwargs):
        arrived.set()
        await resume.wait()
        return await read_snapshot(*args, **kwargs)

    monkeypatch.setattr(submission, "submission_snapshot", pause_before_snapshot)
    submitted = asyncio.create_task(
        client.post(
            "/requests",
            headers=auth_headers(users["owner"], Permission.REQUEST_SUBMIT),
            json={
                "module_slug": "cars",
                "request_type": "create",
                "payload": {
                    "number_plate": "CLEAN POLICY 1",
                    "manufacturer": "A",
                    "make": "B",
                },
            },
        )
    )
    await asyncio.wait_for(arrived.wait(), timeout=5)
    try:
        async with AsyncSession(bind=session.bind) as second:
            await second.execute(
                update(Module)
                .where(Module.slug == "cars")
                .values(requires_approval=False)
            )
            await second.commit()
    finally:
        resume.set()
    response = await asyncio.wait_for(submitted, timeout=5)
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["status"], body["step_plan"]) == ("approved", [])
    await session.execute(
        update(Module).where(Module.slug == "cars").values(requires_approval=True)
    )
    await session.commit()


@pytest.mark.asyncio
async def test_expiry_rechecks_candidate_after_waiting_time_resets(
    client, session, users, monkeypatch
):
    module_id = await session.scalar(select(Module.id).where(Module.slug == "cars"))
    item = ApprovalRequest(
        module_id=module_id,
        request_type="create",
        new_data={"number_plate": "CLEANEXPIRY1"},
        payload_schema_version=1,
        unique_key="CLEANEXPIRY1",
        rejection_limit=3,
        step_plan=[{"step": 1, "name": "Review"}],
        requested_by_id=users["owner"],
        submitted_on=datetime.now(UTC) - timedelta(days=90),
    )
    session.add(item)
    await session.commit()
    request_id = item.id
    scalars = session.scalars

    async def refresh_waiting_time_after_selection(statement, *args, **kwargs):
        result = await scalars(statement, *args, **kwargs)
        if "FROM expirable_requests" in str(statement):
            async with AsyncSession(bind=session.bind) as second:
                await second.execute(
                    update(ApprovalRequest)
                    .where(ApprovalRequest.id == request_id)
                    .values(submitted_on=datetime.now(UTC), request_revision_count=2)
                )
                await second.commit()
        return result

    monkeypatch.setattr(session, "scalars", refresh_waiting_time_after_selection)
    response = await client.post(
        "/jobs/expire-requests",
        headers=auth_headers(users["stranger"], Permission.JOBS_RUN),
    )
    assert response.status_code == 200, response.text
    assert request_id not in response.json()["expired"]


@pytest.mark.asyncio
async def test_draft_cleanup_preserves_recently_saved_draft(
    client, session, users, monkeypatch
):
    module_id = await session.scalar(select(Module.id).where(Module.slug == "cars"))
    draft = ApprovalDraft(
        module_id=module_id,
        owner_id=users["owner"],
        request_type="create",
        new_data={"number_plate": "CLEANDRAFT1"},
        payload_schema_version=1,
        updated_on=datetime.now(UTC) - timedelta(days=90),
    )
    session.add(draft)
    await session.commit()
    draft_id = draft.id
    scalars = session.scalars

    async def save_before_delete(statement, *args, **kwargs):
        if "DELETE FROM approval_drafts" in str(statement):
            async with AsyncSession(bind=session.bind) as second:
                await second.execute(
                    update(ApprovalDraft)
                    .where(ApprovalDraft.id == draft_id)
                    .values(new_data={"number_plate": "CLEANDRAFTEDIT"})
                )
                await second.commit()
        return await scalars(statement, *args, **kwargs)

    monkeypatch.setattr(session, "scalars", save_before_delete)
    response = await client.post(
        "/jobs/cleanup-drafts",
        headers=auth_headers(users["stranger"], Permission.JOBS_RUN),
    )
    assert response.status_code == 200, response.text
    assert draft_id not in response.json()["deleted"]


@pytest.mark.asyncio
async def test_invalid_status_and_oversized_merged_payload(client, users, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "payload_max_bytes", 256)
    headers = auth_headers(
        users["owner"], Permission.REQUEST_SUBMIT, Permission.REQUEST_EDIT
    )
    payload = {"number_plate": "REGRESSION5", "manufacturer": "a" * 100, "make": "b"}
    body = {"module_slug": "cars", "request_type": "create", "payload": payload}
    invalid = await client.post(
        "/requests",
        headers=headers,
        json={
            **body,
            "payload": {**payload, "status": []},
        },
    )
    assert invalid.status_code == 422
    submitted = await client.post("/requests", headers=headers, json=body)
    assert submitted.status_code == 201
    request_id = submitted.json()["id"]
    edited = await client.patch(
        f"/requests/{request_id}",
        headers=headers,
        json={
            "request_revision_count": 1,
            "payload": {"make": "b" * 150},
        },
    )
    assert edited.status_code == 413
