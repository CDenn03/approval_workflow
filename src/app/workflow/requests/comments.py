from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.identity.actor import Actor
from app.identity.permissions import Permission
from app.workflow.requests.models import Comment
from app.workflow.requests.queries import get_request
from app.workflow.requests.read_models import (
    fetch_comments_resolved,
)


async def create_comment(
    session: AsyncSession,
    actor: Actor,
    request_id: int,
    *,
    comment: str,
) -> dict:
    actor.require(Permission.COMMENT_CREATE)
    request = await get_request(session, actor, request_id)
    body = comment.strip()
    if not body:
        raise DomainError(
            "Comment must not be empty",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    row = Comment(
        approval_request_id=request.id,
        request_revision_count=request.request_revision_count,
        comment=body,
        created_by_id=actor.id,
    )
    session.add(row)
    await session.commit()
    comments = await fetch_comments_resolved(session, request_id)
    created = next(c for c in comments if c["id"] == row.id)
    return created
