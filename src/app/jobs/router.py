from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor, get_actor
from app.core.database import get_db
from app.errors import DomainError, raise_http
from app.jobs import service

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.post("/expire-requests")
async def expire_requests(
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> dict:
    try:
        return await service.expire_stale_requests(session, actor)
    except DomainError as error:
        raise_http(error)


@router.post("/cleanup-drafts")
async def cleanup_drafts(
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> dict:
    try:
        return await service.cleanup_stale_drafts(session, actor)
    except DomainError as error:
        raise_http(error)


@router.post("/maintenance")
async def maintenance(
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> dict:
    try:
        return await service.run_maintenance(session, actor)
    except DomainError as error:
        raise_http(error)
