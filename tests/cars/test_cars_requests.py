from __future__ import annotations

from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.models import Car
from app.identity.permissions import Permission
from tests.conftest import auth_headers


def _owner(users: dict[str, int]) -> dict[str, str]:
    return auth_headers(
        users["owner"],
        Permission.REQUEST_SUBMIT,
        Permission.REQUEST_VIEW,
    )


async def test_car_reads_require_permission_and_hide_soft_deleted_cars(
    client: AsyncClient, session: AsyncSession, users: dict[str, int]
) -> None:
    now = datetime.now(UTC)
    details = {
        "manufacturer": "Toyota",
        "make": "Corolla",
        "created_by_id": users["owner"],
        "approved_by_id": users["collaborator"],
        "approved_on": now,
    }
    active = Car(number_plate="KCR 102C", status="active", **details)
    inactive = Car(number_plate="KCR 103D", status="inactive", **details)
    deleted = Car(
        number_plate="KCR 104E",
        status="active",
        deleted_at=now,
        deleted_by_id=users["owner"],
        **details,
    )
    session.add_all((active, inactive, deleted))
    await session.flush()

    reader = auth_headers(users["stranger"], Permission.CARS_VIEW)
    detail_path = f"/cars/{active.id}"
    for path in ("/cars", detail_path):
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers=_owner(users))).status_code == 403

    listing = await client.get("/cars", headers=reader)
    assert listing.status_code == 200, listing.text
    cars = listing.json()
    ids = [car["id"] for car in cars]
    assert ids == sorted(ids)
    assert active.id in ids and inactive.id in ids and deleted.id not in ids

    detail = await client.get(detail_path, headers=reader)
    assert detail.status_code == 200, detail.text
    assert detail.json() == next(car for car in cars if car["id"] == active.id)
    assert detail.json()["number_plate"] == "KCR 102C"
    assert detail.json()["row_version"] == 1
    assert (await client.get(f"/cars/{deleted.id}", headers=reader)).status_code == 404
    assert (await client.get(f"/cars/{deleted.id + 1}", headers=reader)).status_code == 404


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
