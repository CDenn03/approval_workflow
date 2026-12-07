from __future__ import annotations

from fastapi import status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import Actor
from app.errors import DomainError
from app.models import (
    ApprovalDraft,
    ApprovalDraftCollaborator,
    Module,
    User,
)
from app.modules.cars import reject_reserved_keys
from app.modules.registry import get_handler
from app.permissions import Permission


def _require_active_module(module: Module | None) -> Module:
    if module is None or module.deleted_at is not None:
        raise DomainError("Unknown module", status_code=status.HTTP_404_NOT_FOUND)
    if not module.is_active:
        raise DomainError("This module is not accepting requests")
    return module


async def _load_draft(session: AsyncSession, draft_id: int) -> ApprovalDraft:
    draft = await session.scalar(
        select(ApprovalDraft)
        .where(ApprovalDraft.id == draft_id)
        .options(selectinload(ApprovalDraft.collaborators))
    )
    if draft is None:
        raise DomainError("Draft not found", status_code=status.HTTP_404_NOT_FOUND)
    return draft


def _is_collaborator(draft: ApprovalDraft, user_id: int) -> bool:
    return any(row.user_id == user_id for row in draft.collaborators)


def _can_view_or_edit(draft: ApprovalDraft, actor: Actor) -> bool:
    return draft.owner_id == actor.id or _is_collaborator(draft, actor.id)


def _require_viewer(draft: ApprovalDraft, actor: Actor) -> None:
    if not _can_view_or_edit(draft, actor):
        raise DomainError("Draft not found", status_code=status.HTTP_404_NOT_FOUND)


def _require_owner(draft: ApprovalDraft, actor: Actor) -> None:
    if draft.owner_id != actor.id:
        raise DomainError(
            "Only the draft owner may perform this action",
            status_code=status.HTTP_403_FORBIDDEN,
        )


async def open_draft(
    session: AsyncSession,
    actor: Actor,
    *,
    module_slug: str,
    request_type: str,
    record_id: int | None,
    payload: dict | None,
    request_reason: str | None,
) -> ApprovalDraft:
    actor.require(Permission.DRAFT_MANAGE)
    module = _require_active_module(
        await session.scalar(select(Module).where(Module.slug == module_slug))
    )
    handler = get_handler(module.slug)
    old_data, base_version, new_data = await handler.open_payload(
        session,
        request_type=request_type,
        record_id=record_id,
        payload=payload,
    )
    draft = ApprovalDraft(
        module_id=module.id,
        owner_id=actor.id,
        request_type=request_type,
        record_id=None if request_type == "create" else record_id,
        base_record_version=base_version,
        old_data=old_data,
        new_data=new_data,
        payload_schema_version=handler.payload_schema_version,
        request_reason=request_reason,
    )
    session.add(draft)
    await session.commit()
    return await _load_draft(session, draft.id)


async def list_drafts(session: AsyncSession, actor: Actor) -> list[ApprovalDraft]:
    actor.require(Permission.DRAFT_MANAGE)
    collab_draft_ids = select(ApprovalDraftCollaborator.draft_id).where(
        ApprovalDraftCollaborator.user_id == actor.id
    )
    result = await session.scalars(
        select(ApprovalDraft)
        .where(
            or_(
                ApprovalDraft.owner_id == actor.id,
                ApprovalDraft.id.in_(collab_draft_ids),
            )
        )
        .options(selectinload(ApprovalDraft.collaborators))
        .order_by(ApprovalDraft.updated_on.desc())
    )
    return list(result)


async def get_draft(
    session: AsyncSession, actor: Actor, draft_id: int
) -> ApprovalDraft:
    actor.require(Permission.DRAFT_MANAGE)
    draft = await _load_draft(session, draft_id)
    _require_viewer(draft, actor)
    return draft


async def edit_draft(
    session: AsyncSession,
    actor: Actor,
    draft_id: int,
    *,
    new_data: dict | None,
    request_reason: str | None,
) -> ApprovalDraft:
    actor.require(Permission.DRAFT_MANAGE)
    draft = await _load_draft(session, draft_id)
    _require_viewer(draft, actor)

    if new_data is not None:
        if draft.request_type in {"delete", "restore"}:
            raise DomainError("Delete and restore drafts cannot change payload")
        reject_reserved_keys(new_data)
        draft.new_data = new_data

    if request_reason is not None:
        draft.request_reason = request_reason

    await session.commit()
    return await _load_draft(session, draft.id)


async def discard_draft(session: AsyncSession, actor: Actor, draft_id: int) -> None:
    actor.require(Permission.DRAFT_MANAGE)
    draft = await _load_draft(session, draft_id)
    _require_owner(draft, actor)
    await session.delete(draft)
    await session.commit()


async def add_collaborator(
    session: AsyncSession, actor: Actor, draft_id: int, user_id: int
) -> ApprovalDraftCollaborator:
    actor.require(Permission.DRAFT_MANAGE)
    draft = await _load_draft(session, draft_id)
    _require_owner(draft, actor)

    if user_id == draft.owner_id:
        raise DomainError("Owner is already on the draft")

    invitee = await session.scalar(
        select(User).where(User.id == user_id, User.deleted_at.is_(None))
    )
    if invitee is None:
        raise DomainError("User not found", status_code=status.HTTP_404_NOT_FOUND)

    if _is_collaborator(draft, user_id):
        raise DomainError("User is already a collaborator")

    row = ApprovalDraftCollaborator(
        draft_id=draft.id,
        user_id=user_id,
        added_by_id=actor.id,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


async def remove_collaborator(
    session: AsyncSession, actor: Actor, draft_id: int, user_id: int
) -> None:
    actor.require(Permission.DRAFT_MANAGE)
    draft = await _load_draft(session, draft_id)
    _require_owner(draft, actor)

    row = next((c for c in draft.collaborators if c.user_id == user_id), None)
    if row is None:
        raise DomainError(
            "Collaborator not found", status_code=status.HTTP_404_NOT_FOUND
        )
    await session.delete(row)
    await session.commit()


async def module_slug_for(session: AsyncSession, module_id: int) -> str:
    slug = await session.scalar(select(Module.slug).where(Module.id == module_id))
    if slug is None:
        raise DomainError("Unknown module", status_code=status.HTTP_404_NOT_FOUND)
    return slug
