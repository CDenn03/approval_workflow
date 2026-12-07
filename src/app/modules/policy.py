from __future__ import annotations

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.modules.models import Module


def require_active_module(module: Module | None) -> Module:
    if module is None or module.deleted_at is not None:
        raise DomainError("Unknown module", status_code=status.HTTP_404_NOT_FOUND)
    if not module.is_active:
        raise DomainError("This module is not accepting requests")
    return module


async def module_by_slug(session: AsyncSession, slug: str) -> Module:
    return require_active_module(
        await session.scalar(select(Module).where(Module.slug == slug))
    )


async def module_slug_for(session: AsyncSession, module_id: int) -> str:
    slug = await session.scalar(select(Module.slug).where(Module.id == module_id))
    if slug is None:
        raise DomainError("Unknown module", status_code=status.HTTP_404_NOT_FOUND)
    return slug


async def module_info(session: AsyncSession, module_id: int) -> tuple[str, str]:
    module = await session.get(Module, module_id)
    if module is None:
        return "unknown", "Unknown"
    return module.slug, module.display_name


async def submission_snapshot(
    session: AsyncSession, module_id: int
) -> tuple[Module, list]:
    # Administrators lock this same row before changing steps or retiring a module.
    module = require_active_module(
        await session.scalar(
            select(Module)
            .where(Module.id == module_id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    )
    step_plan = await session.scalar(select(func.resolve_step_plan(module.id)))
    if step_plan is None or (module.requires_approval and not step_plan):
        raise DomainError("Approval plan could not be resolved", status_code=409)
    return module, step_plan
