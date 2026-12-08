from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars import service
from app.cars.schemas import (
    CarsCreateRequestBody,
    CarsSubmitRequestBody,
    CarsTargetRequestBody,
    CarsUpdateRequestBody,
)
from app.core.database import get_db
from app.core.errors import DomainError, raise_http
from app.identity.actor import Actor
from app.identity.dependencies import get_actor
from app.workflow.requests.responses import request_response
from app.workflow.requests.schemas import RequestResponse

router = APIRouter(prefix="/cars", tags=["cars"])


@router.post(
    "/requests",
    response_model=RequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a cars approval request",
)
async def create_car_request(
    body: CarsCreateRequestBody,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.submit_cars_request(
            session,
            actor,
            request_type="create",
            record_id=None,
            payload=body.payload.model_dump(),
            request_reason=body.request_reason,
        )
    except DomainError as error:
        raise_http(error)
    return await request_response(session, request)


@router.post(
    "/requests/update",
    response_model=RequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Update a car via approval",
)
async def update_car_request(
    body: CarsUpdateRequestBody,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.submit_cars_request(
            session,
            actor,
            request_type="update",
            record_id=body.record_id,
            payload=body.payload.model_dump(exclude_none=True),
            request_reason=body.request_reason,
        )
    except DomainError as error:
        raise_http(error)
    return await request_response(session, request)


@router.post(
    "/requests/delete",
    response_model=RequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Delete a car via approval",
)
async def delete_car_request(
    body: CarsTargetRequestBody,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.submit_cars_request(
            session,
            actor,
            request_type="delete",
            record_id=body.record_id,
            payload=None,
            request_reason=body.request_reason,
        )
    except DomainError as error:
        raise_http(error)
    return await request_response(session, request)


@router.post(
    "/requests/restore",
    response_model=RequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Restore a car via approval",
)
async def restore_car_request(
    body: CarsTargetRequestBody,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.submit_cars_request(
            session,
            actor,
            request_type="restore",
            record_id=body.record_id,
            payload=None,
            request_reason=body.request_reason,
        )
    except DomainError as error:
        raise_http(error)
    return await request_response(session, request)


@router.post(
    "/requests/submit",
    response_model=RequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit any cars request type after module validation",
    include_in_schema=True,
)
async def submit_car_request(
    body: CarsSubmitRequestBody,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    """Fallback entry that still validates through the cars module first."""
    try:
        request = await service.submit_cars_request(
            session,
            actor,
            request_type=body.request_type,
            record_id=body.record_id,
            payload=body.payload,
            request_reason=body.request_reason,
        )
    except DomainError as error:
        raise_http(error)
    return await request_response(session, request)
