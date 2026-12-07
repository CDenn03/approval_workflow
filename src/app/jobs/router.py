from fastapi import APIRouter, Depends, Query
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


@router.post("/ensure-history-partitions")
async def ensure_history_partitions(
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> dict:
    try:
        return await service.ensure_history_partitions(session, actor)
    except DomainError as error:
        raise_http(error)


@router.post("/prune-history")
async def prune_history(
    execute: bool = Query(
        False,
        description="Ignored for safety: API is dry-run only. Use the runner.",
    ),
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> dict:
    del execute  # API never executes; runner + maintenance role does.
    try:
        return await service.prune_history_partitions(
            session, actor, execute=False, allow_execute=False
        )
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
