from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor
from app.errors import DomainError
from app.models import Module, ModuleApprovalStep
from app.modules.registry import get_handler, registered_slugs
from app.permissions import Permission

_UNSET: Any = object()


async def list_modules(session: AsyncSession, actor: Actor) -> list[Module]:
    actor.require(Permission.MODULE_CONFIGURE)
    rows = await session.scalars(select(Module).order_by(Module.slug))
    return list(rows)


async def get_module(session: AsyncSession, actor: Actor, slug: str) -> Module:
    actor.require(Permission.MODULE_CONFIGURE)
    module = await session.scalar(select(Module).where(Module.slug == slug))
    if module is None:
        raise DomainError("Unknown module", status_code=status.HTTP_404_NOT_FOUND)
    return module


async def update_module(
    session: AsyncSession,
    actor: Actor,
    slug: str,
    *,
    display_name: str | None,
    requires_approval: bool | None,
    is_active: bool | None,
    max_rejections: int | None,
    expire_pending: bool | None,
    pending_expiry_days: Any = _UNSET,
) -> Module:
    actor.require(Permission.MODULE_CONFIGURE)
    module = await get_module(session, actor, slug)
    if module.deleted_at is not None:
        raise DomainError("Module is retired")

    if display_name is not None:
        if not display_name.strip():
            raise DomainError(
                "display_name must not be empty",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        module.display_name = display_name.strip()
    if requires_approval is not None:
        module.requires_approval = requires_approval
    if is_active is not None:
        module.is_active = is_active
    if max_rejections is not None:
        if max_rejections < 1:
            raise DomainError(
                "max_rejections must be >= 1",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        module.max_rejections = max_rejections
    if expire_pending is not None:
        module.expire_pending = expire_pending
    if pending_expiry_days is not _UNSET:
        if pending_expiry_days is not None and int(pending_expiry_days) < 1:
            raise DomainError(
                "pending_expiry_days must be >= 1",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        module.pending_expiry_days = (
            None if pending_expiry_days is None else int(pending_expiry_days)
        )

    await session.commit()
    await session.refresh(module)
    return module


async def list_steps(
    session: AsyncSession, actor: Actor, slug: str
) -> list[ModuleApprovalStep]:
    module = await get_module(session, actor, slug)
    rows = await session.scalars(
        select(ModuleApprovalStep)
        .where(ModuleApprovalStep.module_id == module.id)
        .order_by(ModuleApprovalStep.step_number)
    )
    return list(rows)


async def replace_steps(
    session: AsyncSession,
    actor: Actor,
    slug: str,
    steps: list[dict],
) -> list[ModuleApprovalStep]:
    actor.require(Permission.MODULE_CONFIGURE)
    module = await session.scalar(select(Module).where(Module.slug == slug).with_for_update())
    if module is None:
        raise DomainError("Unknown module", status_code=404)
    if module.deleted_at is not None:
        raise DomainError("Module is retired")

    existing = list(await session.scalars(
        select(ModuleApprovalStep).where(ModuleApprovalStep.module_id == module.id)
    ))
    keys_by_number = {row.step_number: row.permission_key for row in existing}
    created: list[ModuleApprovalStep] = []
    seen_numbers: set[int] = set()
    seen_keys: set[str] = set()
    for step in steps:
        number = int(step["step_number"])
        name = str(step["name"]).strip()
        is_active = bool(step.get("is_active", True))
        if number < 1:
            raise DomainError(
                "step_number must be >= 1",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        if not name:
            raise DomainError(
                "step name must not be empty",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        if number in seen_numbers:
            raise DomainError(
                "Duplicate step_number",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        seen_numbers.add(number)
        key = step.get("permission_key") or keys_by_number.get(number) or f"step_{number}"
        if key == "review" or key in seen_keys:
            raise DomainError("Step permission keys must be unique and cannot use 'review'", status_code=422)
        seen_keys.add(key)
        row = ModuleApprovalStep(
            module_id=module.id,
            step_number=number,
            name=name,
            permission_key=key,
            is_active=is_active,
        )
        created.append(row)

    for row in existing:
        await session.delete(row)
    await session.flush()
    session.add_all(created)
    await session.commit()
    return await list_steps(session, actor, slug)


async def retire_module(session: AsyncSession, actor: Actor, slug: str) -> Module:
    actor.require(Permission.MODULE_CONFIGURE)
    module = await get_module(session, actor, slug)
    if module.deleted_at is not None:
        return module

    # Ensure handler still known so ops can't retire unknown registry gaps silently
    if slug in registered_slugs():
        get_handler(slug)

    module.deleted_at = datetime.now(UTC)
    module.is_active = False
    await session.execute(
        text("SELECT expire_open_requests_for_module(:module_id)"),
        {"module_id": module.id},
    )
    await session.commit()
    await session.refresh(module)
    return module
