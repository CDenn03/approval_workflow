from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.identity.actor import Actor
from app.identity.dependencies import get_actor
from app.workflow import submission
from app.workflow.requests import (
    comments,
    decisions,
    queries,
    resubmission,
    transitions,
)
from app.workflow.requests.responses import request_response
from app.workflow.requests.schemas import (
    CommentCreateRequest,
    CommentItem,
    DecideRequest,
    DecisionItem,
    EditRequestBody,
    HistoryItem,
    QueueItem,
    RequestResponse,
    SubmitApprovalRequest,
)

router = APIRouter(prefix="/requests", tags=["requests"])


@router.post("", response_model=RequestResponse, status_code=status.HTTP_201_CREATED)
async def submit_approval_request(
    body: SubmitApprovalRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    request = await submission.submit_approval_request(
        session,
        actor,
        module_slug=body.module_slug,
        request_type=body.request_type,
        record_id=body.record_id,
        payload=body.payload,
        request_reason=body.request_reason,
    )
    return await request_response(session, request)


@router.get("", response_model=list[RequestResponse])
async def list_my_requests(
    status_filter: str | None = Query(None, alias="status"),
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[RequestResponse]:
    requests = await queries.list_my_requests(
        session, actor, status_filter=status_filter
    )
    return [await request_response(session, request) for request in requests]


@router.get("/queue", response_model=list[QueueItem])
async def list_queue(
    module_slug: str | None = None,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[QueueItem]:
    rows = await queries.list_pending_queue(session, actor, module_slug=module_slug)
    return [QueueItem.model_validate(row) for row in rows]


@router.get("/{request_id}", response_model=RequestResponse)
async def get_request(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    request = await queries.get_request(session, actor, request_id)
    return await request_response(session, request)


@router.get("/{request_id}/history", response_model=list[HistoryItem])
async def get_history(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[HistoryItem]:
    rows = await queries.list_history(session, actor, request_id)
    return [HistoryItem.model_validate(row) for row in rows]


@router.get("/{request_id}/decisions", response_model=list[DecisionItem])
async def get_decisions(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[DecisionItem]:
    rows = await queries.list_decisions(session, actor, request_id)
    return [DecisionItem.model_validate(row) for row in rows]


@router.get("/{request_id}/comments", response_model=list[CommentItem])
async def get_comments(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[CommentItem]:
    rows = await queries.list_comments(session, actor, request_id)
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
    row = await comments.create_comment(
        session, actor, request_id, comment=body.comment
    )
    return CommentItem.model_validate(row)


@router.post("/{request_id}/approve", response_model=RequestResponse)
async def approve_request(
    request_id: int,
    body: DecideRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    request = await decisions.approve_request(
        session,
        actor,
        request_id,
        request_revision_count=body.request_revision_count,
        current_step=body.current_step,
        reason=body.reason,
    )
    return await request_response(session, request)


@router.post("/{request_id}/reject", response_model=RequestResponse)
async def reject_request(
    request_id: int,
    body: DecideRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    request = await decisions.reject_request(
        session,
        actor,
        request_id,
        request_revision_count=body.request_revision_count,
        current_step=body.current_step,
        reason=body.reason,
    )
    return await request_response(session, request)


@router.patch("/{request_id}", response_model=RequestResponse)
async def edit_request(
    request_id: int,
    body: EditRequestBody,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    request = await transitions.edit_request(
        session,
        actor,
        request_id,
        request_revision_count=body.request_revision_count,
        payload=body.payload,
        request_reason=body.request_reason,
    )
    return await request_response(session, request)


@router.post("/{request_id}/withdraw", response_model=RequestResponse)
async def withdraw_request(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    request = await transitions.withdraw_request(session, actor, request_id)
    return await request_response(session, request)


@router.post("/{request_id}/resubmit", response_model=RequestResponse)
async def resubmit_request(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    request = await resubmission.resubmit_request(session, actor, request_id)
    return await request_response(session, request)


@router.post("/{request_id}/discard", response_model=RequestResponse)
async def discard_request(
    request_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    request = await transitions.discard_request(session, actor, request_id)
    return await request_response(session, request)
