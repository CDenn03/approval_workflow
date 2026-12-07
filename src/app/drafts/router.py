from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor, get_actor
from app.core.database import get_db
from app.drafts import service
from app.drafts.schemas import (
    CollaboratorCreateRequest,
    CollaboratorResponse,
    DraftResponse,
    EditDraftRequest,
    OpenDraftRequest,
)
from app.errors import DomainError, raise_http
from app.models import ApprovalDraft, ApprovalRequest
from app.requests.schemas import RequestResponse
from app.resolved import request_resolved_fields

router = APIRouter(prefix="/drafts", tags=["drafts"])


async def _to_response(session: AsyncSession, draft: ApprovalDraft) -> DraftResponse:
    return DraftResponse(
        id=draft.id,
        module_id=draft.module_id,
        module_slug=await service.module_slug_for(session, draft.module_id),
        owner_id=draft.owner_id,
        request_type=draft.request_type,
        record_id=draft.record_id,
        base_record_version=draft.base_record_version,
        old_data=draft.old_data,
        new_data=draft.new_data,
        payload_schema_version=draft.payload_schema_version,
        request_reason=draft.request_reason,
        source_request_id=draft.source_request_id,
        created_on=draft.created_on,
        updated_on=draft.updated_on,
        collaborators=[
            CollaboratorResponse.model_validate(row) for row in draft.collaborators
        ],
    )


@router.post("", response_model=DraftResponse, status_code=status.HTTP_201_CREATED)
async def open_draft(
    body: OpenDraftRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> DraftResponse:
    try:
        draft = await service.open_draft(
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
    return await _to_response(session, draft)


@router.get("", response_model=list[DraftResponse])
async def list_drafts(
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[DraftResponse]:
    try:
        drafts = await service.list_drafts(session, actor)
    except DomainError as error:
        raise_http(error)
    return [await _to_response(session, draft) for draft in drafts]


@router.get("/{draft_id}", response_model=DraftResponse)
async def get_draft(
    draft_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> DraftResponse:
    try:
        draft = await service.get_draft(session, actor, draft_id)
    except DomainError as error:
        raise_http(error)
    return await _to_response(session, draft)


@router.patch("/{draft_id}", response_model=DraftResponse)
async def edit_draft(
    draft_id: int,
    body: EditDraftRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> DraftResponse:
    try:
        draft = await service.edit_draft(
            session,
            actor,
            draft_id,
            new_data=body.new_data,
            request_reason=body.request_reason,
        )
    except DomainError as error:
        raise_http(error)
    return await _to_response(session, draft)


@router.delete("/{draft_id}", status_code=status.HTTP_204_NO_CONTENT)
async def discard_draft(
    draft_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> Response:
    try:
        await service.discard_draft(session, actor, draft_id)
    except DomainError as error:
        raise_http(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{draft_id}/collaborators",
    response_model=CollaboratorResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_collaborator(
    draft_id: int,
    body: CollaboratorCreateRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> CollaboratorResponse:
    try:
        row = await service.add_collaborator(session, actor, draft_id, body.user_id)
    except DomainError as error:
        raise_http(error)
    return CollaboratorResponse.model_validate(row)


@router.delete(
    "/{draft_id}/collaborators/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_collaborator(
    draft_id: int,
    user_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> Response:
    try:
        await service.remove_collaborator(session, actor, draft_id, user_id)
    except DomainError as error:
        raise_http(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _request_response(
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


@router.post(
    "/{draft_id}/submit",
    response_model=RequestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def submit_draft(
    draft_id: int,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> RequestResponse:
    try:
        request = await service.submit_draft(session, actor, draft_id)
    except DomainError as error:
        raise_http(error)
    return await _request_response(session, request)
