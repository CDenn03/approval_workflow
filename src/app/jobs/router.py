from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.errors import DomainError, raise_http
from app.identity.actor import Actor
from app.identity.dependencies import get_actor
from app.identity.permissions import Permission
from app.jobs import service
from app.workflow.drafts.cleanup import cleanup_stale_drafts as clean_drafts
from app.workflow.requests.expiry import expire_stale_requests

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.post("/expire-requests")
async def expire_requests(
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> dict:
    actor.require(Permission.JOBS_RUN)
    try:
        return await expire_stale_requests(session)
    except DomainError as error:
        raise_http(error)


@router.post("/cleanup-drafts")
async def cleanup_drafts(
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> dict:
    actor.require(Permission.JOBS_RUN)
    try:
        return await clean_drafts(session)
    except DomainError as error:
        raise_http(error)


@router.post("/ensure-history-partitions")
async def ensure_history_partitions(
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> dict:
    actor.require(Permission.JOBS_RUN)
    try:
        return await service.ensure_history_partitions(session)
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
    actor.require(Permission.JOBS_RUN)
    try:
        return await service.prune_history_partitions(
            session, execute=False, allow_execute=False
        )
    except DomainError as error:
        raise_http(error)


@router.post("/maintenance")
async def maintenance(
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> dict:
    actor.require(Permission.JOBS_RUN)
    try:
        return await service.run_maintenance(session)
    except DomainError as error:
        raise_http(error)
