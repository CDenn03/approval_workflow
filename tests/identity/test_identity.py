import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import DomainError
from app.identity.models import IdentityAudit, UserSession
from app.identity.permissions import Permission
from app.identity.sessions import refresh
from app.identity.tokens import issue_access, read_access
from tests.conftest import auth_headers

PASSWORD = "test fixture only password 123"


def bearer(pair: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {pair['access_token']}"}


async def provision(client, users, label: str) -> tuple[dict, dict, int]:
    admin = auth_headers(users["stranger"], Permission.IDENTITY_MANAGE)
    created = await client.post("/identity/roles", headers=admin, json={"code": label})
    assert created.status_code == 201, created.text
    role_id = created.json()["id"]
    grants = await client.put(
        f"/identity/roles/{role_id}/permissions",
        headers=admin,
        json={"permissions": ["request.view"]},
    )
    assert grants.status_code == 200, grants.text
    invite = await client.post(
        "/identity/users",
        headers=admin,
        json={
            "name": label,
            "username": label,
            "email": f"{label}@example.com",
            "role_id": role_id,
        },
    )
    assert invite.status_code == 201, invite.text
    payload = invite.json()
    response = await client.post(
        "/auth/activate",
        json={"token": payload["token"], "password": PASSWORD},
    )
    assert response.status_code == 204, response.text
    return admin, payload, role_id


async def login(client, identifier: str, **extra) -> dict:
    response = await client.post(
        "/auth/login", json={"identifier": identifier, "password": PASSWORD, **extra}
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_activation_login_grant_change_and_logout(client, users):
    admin, invite, role_id = await provision(client, users, "auth-lifecycle")
    repeated = await client.post(
        "/auth/activate", json={"token": invite["token"], "password": PASSWORD}
    )
    assert repeated.status_code == 401
    pair = await login(client, "AUTH-LIFECYCLE@EXAMPLE.COM")
    assert read_access(pair["access_token"]).permissions == {"request.view"}
    assert (await client.get("/requests", headers=bearer(pair))).status_code == 200
    assert (
        await client.get("/identity/roles", headers=bearer(pair))
    ).status_code == 403

    grants = await client.put(
        f"/identity/roles/{role_id}/permissions",
        headers=admin,
        json={"permissions": ["draft.manage"]},
    )
    assert grants.status_code == 200
    assert (await client.get("/requests", headers=bearer(pair))).status_code == 401
    response = await client.post(
        "/auth/refresh", json={"refresh_token": pair["refresh_token"]}
    )
    assert response.status_code == 200, response.text
    renewed = response.json()
    assert read_access(renewed["access_token"]).permissions == {"draft.manage"}
    assert (await client.get("/drafts", headers=bearer(renewed))).status_code == 200
    assert (await client.get("/requests", headers=bearer(renewed))).status_code == 403

    sign_out = await client.post("/auth/logout", headers=bearer(renewed))
    assert sign_out.status_code == 204
    assert (await client.get("/drafts", headers=bearer(renewed))).status_code == 401


@pytest.mark.asyncio
async def test_role_reassignment_disable_and_password_reset_revoke_sessions(
    client, users, session
):
    admin, invite, original_role = await provision(client, users, "auth-recovery")
    user_path = f"/identity/users/{invite['user_id']}"
    pair = await login(client, "auth-recovery")
    role = await client.post(
        "/identity/roles", headers=admin, json={"code": "auth-new-role"}
    )
    assert role.status_code == 201
    assert (
        await client.patch(
            user_path, headers=admin, json={"role_id": role.json()["id"]}
        )
    ).status_code == 200
    assert (await client.get("/requests", headers=bearer(pair))).status_code == 401
    assert (
        await client.post(
            "/auth/refresh", json={"refresh_token": pair["refresh_token"]}
        )
    ).status_code == 401

    changed = await client.patch(
        user_path, headers=admin, json={"role_id": original_role}
    )
    assert changed.status_code == 200
    pair = await login(client, "auth-recovery")
    assert (
        await client.patch(user_path, headers=admin, json={"is_enabled": False})
    ).status_code == 200
    assert (await client.get("/requests", headers=bearer(pair))).status_code == 401
    blocked = await client.post(
        "/auth/login", json={"identifier": "auth-recovery", "password": PASSWORD}
    )
    assert blocked.status_code == 401

    assert (
        await client.patch(user_path, headers=admin, json={"is_enabled": True})
    ).status_code == 200
    pair = await login(client, "auth-recovery")
    credential = await client.post(f"{user_path}/credential-token", headers=admin)
    assert credential.status_code == 200, credential.text
    assert credential.json()["purpose"] == "reset"
    new_password = "another fixture only password 456"
    reset = await client.post(
        "/auth/reset-password",
        json={"token": credential.json()["token"], "password": new_password},
    )
    assert reset.status_code == 204, reset.text
    assert (await client.get("/requests", headers=bearer(pair))).status_code == 401
    repeat = await client.post(
        "/auth/reset-password",
        json={"token": credential.json()["token"], "password": new_password},
    )
    assert repeat.status_code == 401
    new_login = await client.post(
        "/auth/login", json={"identifier": "auth-recovery", "password": new_password}
    )
    assert new_login.status_code == 200, new_login.text
    assert (
        await client.get("/requests", headers=bearer(new_login.json()))
    ).status_code == 200

    events = set(
        await session.scalars(
            select(IdentityAudit.event).where(
                IdentityAudit.user_id == invite["user_id"]
            )
        )
    )
    assert {
        "user_provisioned",
        "password_set",
        "login",
        "password_reset",
        "user_role_changed",
        "user_disabled",
    } <= events


@pytest.mark.asyncio
async def test_concurrent_refresh_has_one_successor_and_reuse_revokes_it(
    client, users, session
):
    await provision(client, users, "auth-concurrent")
    pair = await login(client, "auth-concurrent")

    async def rotate():
        async with AsyncSession(
            bind=session.bind, expire_on_commit=False
        ) as independent:
            try:
                return await refresh(independent, pair["refresh_token"])
            except DomainError as error:
                return error

    first, second = await asyncio.gather(rotate(), rotate())
    successful = [
        result for result in (first, second) if not isinstance(result, DomainError)
    ]
    assert len(successful) == 1
    assert [
        result.status_code
        for result in (first, second)
        if isinstance(result, DomainError)
    ] == [401]
    token = successful[0].access_token
    current = await session.get(
        UserSession, read_access(token).session_id, populate_existing=True
    )
    assert current is not None and current.revoked_at is not None
    assert (
        await client.get("/requests", headers=bearer({"access_token": token}))
    ).status_code == 401


@pytest.mark.asyncio
async def test_browser_cookie_origin_and_rejection_of_old_headers(
    client, users, monkeypatch
):
    await provision(client, users, "auth-browser")
    monkeypatch.setattr(get_settings(), "auth_browser_origin", "https://test")
    login_body = {
        "identifier": "auth-browser",
        "password": PASSWORD,
        "use_cookie": True,
    }
    response = await client.post("/auth/login", json=login_body)
    assert response.status_code == 403
    response = await client.post(
        "/auth/login", json=login_body, headers={"Origin": "https://test"}
    )
    assert response.status_code == 200, response.text
    assert "refresh_token" not in response.json()
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie
    assert (
        await client.post("/auth/refresh", headers={"Origin": "https://other"})
    ).status_code == 403
    response = await client.post("/auth/refresh", headers={"Origin": "https://test"})
    assert response.status_code == 200, response.text
    pair = response.json()
    assert (await client.get("/requests", headers=bearer(pair))).status_code == 200
    assert (
        await client.get(
            "/requests",
            headers={"X-User-Id": str(users["owner"]), "X-Permissions": "request.view"},
        )
    ).status_code == 401
    assert (
        await client.post("/auth/logout", headers={"Origin": "https://test"})
    ).status_code == 204
    assert (await client.get("/requests", headers=bearer(pair))).status_code == 401


@pytest.mark.asyncio
async def test_access_token_from_another_audience_is_rejected(
    client, users, monkeypatch
):
    await provision(client, users, "auth-audience")
    token = (await login(client, "auth-audience"))["access_token"]
    claims = read_access(token)
    with monkeypatch.context() as patch:
        patch.setattr(get_settings(), "auth_audience", "another-api")
        invalid, _ = issue_access(claims, datetime.now(UTC) + timedelta(minutes=5))
    response = await client.get("/requests", headers=bearer({"access_token": invalid}))
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_module_scoped_visibility_and_separate_delete_grant(
    client, users, session
):
    from app.modules.models import Module
    from app.workflow.requests.models import ApprovalRequest

    cars = await session.scalar(select(Module).where(Module.slug == "cars"))
    other = Module(slug="other_module", display_name="Other module")
    session.add(other)
    await session.flush()
    requests = [
        ApprovalRequest(
            module_id=module.id,
            request_type="create",
            new_data={"number_plate": code},
            payload_schema_version=1,
            unique_key=code,
            rejection_limit=3,
            step_plan=[{"step": 1, "name": "Review", "permission_key": "review"}],
            requested_by_id=users["owner"],
        )
        for module, code in ((cars, "IDENTITYSCOPE1"), (other, "IDENTITYSCOPE2"))
    ]
    session.add_all(requests)
    await session.commit()
    cars_id, other_id = (item.id for item in requests)

    reviewer = auth_headers(
        users["collaborator"], Permission.REQUEST_VIEW, "request.view.cars"
    )
    queue = await client.get("/requests/queue", headers=reviewer)
    assert queue.status_code == 200, queue.text
    ids = {request["id"] for request in queue.json()}
    assert cars_id in ids and other_id not in ids
    assert (
        await client.get(f"/requests/{cars_id}/comments", headers=reviewer)
    ).status_code == 200
    assert (
        await client.get(f"/requests/{other_id}", headers=reviewer)
    ).status_code == 404
    assert (
        await client.get("/requests/queue?module_slug=other_module", headers=reviewer)
    ).status_code == 403

    owner = auth_headers(users["owner"], Permission.REQUEST_SUBMIT)
    response = await client.post(
        "/requests",
        headers=owner,
        json={"module_slug": "cars", "request_type": "delete", "record_id": 1},
    )
    assert response.status_code == 403, response.text


@pytest.mark.asyncio
async def test_logout_all_revokes_both_login_sessions(client, users):
    await provision(client, users, "auth-all-sessions")
    first = await login(client, "auth-all-sessions")
    second = await login(client, "auth-all-sessions")
    for pair in (first, second):
        assert (await client.get("/requests", headers=bearer(pair))).status_code == 200

    response = await client.post("/auth/logout-all", headers=bearer(first))
    assert response.status_code == 204
    for pair in (first, second):
        assert (await client.get("/requests", headers=bearer(pair))).status_code == 401
        refreshed = await client.post(
            "/auth/refresh", json={"refresh_token": pair["refresh_token"]}
        )
        assert refreshed.status_code == 401
