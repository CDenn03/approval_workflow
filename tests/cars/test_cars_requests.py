from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.identity.permissions import Permission
from tests.conftest import auth_headers


def _owner(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["owner"],
        Permission.REQUEST_SUBMIT,
        Permission.REQUEST_VIEW,
    )


@pytest.mark.asyncio
async def test_cars_create_request_validates_then_submits(
    client: AsyncClient, users: dict[str, int]
) -> None:
    response = await client.post(
        "/cars/requests",
        headers=_owner(users),
        json={
            "payload": {
                "number_plate": "KCR 100A",
                "manufacturer": "Toyota",
                "make": "Corolla",
                "status": "active",
            }
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "pending"
    assert body["module_slug"] == "cars"
    assert body["unique_key"] == "KCR100A"
    assert body["new_data"]["make"] == "Corolla"


@pytest.mark.asyncio
async def test_cars_create_request_rejects_invalid_payload(
    client: AsyncClient, users: dict[str, int]
) -> None:
    response = await client.post(
        "/cars/requests",
        headers=_owner(users),
        json={
            "payload": {
                "number_plate": "KCR 101B",
                "manufacturer": "",
                "make": "Corolla",
            }
        },
    )
    assert response.status_code == 422
