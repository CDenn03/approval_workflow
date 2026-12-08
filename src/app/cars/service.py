from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.cars import repository
from app.cars.handler import CarsModuleHandler
from app.cars.models import Car
from app.core.errors import DomainError
from app.identity.actor import Actor
from app.identity.permissions import Permission
from app.workflow.requests.models import ApprovalRequest
from app.workflow.submission import submit_approval_request


async def list_cars(session: AsyncSession, actor: Actor) -> list[Car]:
    actor.require(Permission.CARS_VIEW)
    return await repository.list_cars(session)


async def get_car(session: AsyncSession, actor: Actor, car_id: int) -> Car:
    actor.require(Permission.CARS_VIEW)
    car = await repository.get_car(session, car_id)
    if car is None:
        raise DomainError("Car not found", status_code=404)
    return car


async def submit_cars_request(
    session: AsyncSession,
    actor: Actor,
    *,
    request_type: str,
    record_id: int | None,
    payload: dict[str, Any] | None,
    request_reason: str | None,
) -> ApprovalRequest:
    return await submit_approval_request(
        session,
        actor,
        module_slug=CarsModuleHandler.slug,
        request_type=request_type,
        record_id=record_id,
        payload=payload,
        request_reason=request_reason,
    )
