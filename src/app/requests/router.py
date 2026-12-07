from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor, get_actor
from app.core.database import get_db
from app.errors import DomainError, raise_http
from app.models import ApprovalRequest
from app.requests import service
from app.requests.schemas import (
    CommentCreateRequest,
    CommentItem,
    DecideRequest,
    DecisionItem,
    DirectSubmitRequest,
    EditRequestBody,
    HistoryItem,
    QueueItem,
    RequestResponse,
)
from app.resolved import request_resolved_fields

router = APIRouter(prefix="/requests", tags=["requests"])


async def _to_response(
    session: AsyncSession, request: ApprovalRequest
) -> RequestResponse:
    resolved = await request_resolved_fields(session, request)
    return RequestResponse(
        id=request.id,
        module_id=request.module_id,
        module_slug=resolved["module_slug"],
        module_name=resolved["module_name"],
        record_id=request.record_id,
        request_type=request.request_type,
        old_data=request.old_data,
        new_data=request.new_data,
        payload_schema_version=request.payload_schema_version,
        base_record_version=request.base_record_version,
        unique_key=request.unique_key,
        request_reason=request.request_reason,
        decision_reason=request.decision_reason,
        status=request.status,
        rejection_count=request.rejection_count,
        rejection_limit=request.rejection_limit,
        is_resubmittable=resolved["is_resubmittable"],
        request_revision_count=request.request_revision_count,
        current_step=request.current_step,
        is_last_step=resolved["is_last_step"],
        total_steps=resolved["total_steps"],
        current_step_name=resolved["current_step_name"],
        step_plan=list(request.step_plan or []),
        created_on=request.created_on,
        submitted_on=request.submitted_on,
        updated_on=request.updated_on,
        requested_by_id=request.requested_by_id,
        requested_by_name=resolved["requested_by_name"],
        reviewed_by_id=request.reviewed_by_id,
        reviewed_by_name=resolved["reviewed_by_name"],
        reviewed_on=request.reviewed_on,
    )


@router.post("", response_model=RequestResponse, status_code=status.HTTP_201_CREATED)
async def submit_direct(
    body: DirectSubmitRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.submit_direct(
            session,
            actor,
            module_slug=body.module_slug,
            request_type=body.request_type,
            record_id=body.record_id,
            payload=body.payload,
            request_reason=body.request_reason,
        )
    except DomainError as error:
        raise_http(error)
    return await _to_response(session, request)


@router.get("", response_model=list[RequestResponse])
async def list_my_requests(
    status_filter: str | None = Query(None, alias="status"),
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[RequestResponse]:
    try:
        requests = await service.list_my_requests(
            session, actor, status_filter=status_filter
        )
    except DomainError as error:
        raise_http(error)
    return [await _to_response(session, request) for request in requests]


@router.get("/queue", response_model=list[QueueItem])
async def list_queue(
    module_slug: str | None = None,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[QueueItem]:
    try:
        rows = await service.list_pending_queue(
            session, actor, module_slug=module_slug
        )
    except DomainError as error:
        raise_http(error)
    return [QueueItem.model_validate(row) for row in rows]


@router.get("/{request_id}", response_model=RequestResponse)
async def get_request(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.get_request(session, actor, request_id)
    except DomainError as error:
        raise_http(error)
    return await _to_response(session, request)


@router.get("/{request_id}/history", response_model=list[HistoryItem])
async def get_history(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[HistoryItem]:
    try:
        rows = await service.list_history(session, actor, request_id)
    except DomainError as error:
        raise_http(error)
    return [HistoryItem.model_validate(row) for row in rows]


@router.get("/{request_id}/decisions", response_model=list[DecisionItem])
async def get_decisions(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[DecisionItem]:
    try:
        rows = await service.list_decisions(session, actor, request_id)
    except DomainError as error:
        raise_http(error)
    return [DecisionItem.model_validate(row) for row in rows]


@router.get("/{request_id}/comments", response_model=list[CommentItem])
async def get_comments(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[CommentItem]:
    try:
        rows = await service.list_comments(session, actor, request_id)
    except DomainError as error:
        raise_http(error)
    return [CommentItem.model_validate(row) for row in rows]


@router.post(
    "/{request_id}/comments",
    response_model=CommentItem,
    status_code=status.HTTP_201_CREATED,
)
async def add_comment(
    request_id: int,
    body: CommentCreateRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> CommentItem:
    try:
        row = await service.create_comment(
            session, actor, request_id, comment=body.comment
        )
    except DomainError as error:
        raise_http(error)
    return CommentItem.model_validate(row)


@router.post("/{request_id}/approve", response_model=RequestResponse)
async def approve_request(
    request_id: int,
    body: DecideRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.approve_request(
            session,
            actor,
            request_id,
            request_revision_count=body.request_revision_count,
            current_step=body.current_step,
            reason=body.reason,
        )
    except DomainError as error:
        raise_http(error)
    return await _to_response(session, request)


@router.post("/{request_id}/reject", response_model=RequestResponse)
async def reject_request(
    request_id: int,
    body: DecideRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.reject_request(
            session,
            actor,
            request_id,
            request_revision_count=body.request_revision_count,
            current_step=body.current_step,
            reason=body.reason,
        )
    except DomainError as error:
        raise_http(error)
    return await _to_response(session, request)


@router.patch("/{request_id}", response_model=RequestResponse)
async def edit_request(
    request_id: int,
    body: EditRequestBody,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.edit_request(
            session,
            actor,
            request_id,
            request_revision_count=body.request_revision_count,
            payload=body.payload,
            request_reason=body.request_reason,
        )
    except DomainError as error:
        raise_http(error)
    return await _to_response(session, request)


@router.post("/{request_id}/withdraw", response_model=RequestResponse)
async def withdraw_request(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.withdraw_request(session, actor, request_id)
    except DomainError as error:
        raise_http(error)
    return await _to_response(session, request)


@router.post("/{request_id}/resubmit", response_model=RequestResponse)
async def resubmit_request(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.resubmit_request(session, actor, request_id)
    except DomainError as error:
        raise_http(error)
    return await _to_response(session, request)


@router.post("/{request_id}/discard", response_model=RequestResponse)
async def discard_request(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.discard_request(session, actor, request_id)
    except DomainError as error:
        raise_http(error)
    return await _to_response(session, request)
