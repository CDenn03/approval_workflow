from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.errors import DomainError, raise_http
from app.identity.actor import Actor
from app.identity.dependencies import get_actor
from app.modules import service
from app.modules.schemas import (
    ModuleResponse,
    ModuleStepReplaceRequest,
    ModuleStepResponse,
    ModuleUpdateRequest,
)

router = APIRouter(prefix="/modules", tags=["modules"])


@router.get("", response_model=list[ModuleResponse])
async def list_modules(
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[ModuleResponse]:
    try:
        modules = await service.list_modules(session, actor)
    except DomainError as error:
        raise_http(error)
    return [ModuleResponse.model_validate(m) for m in modules]


@router.get("/{slug}", response_model=ModuleResponse)
async def get_module(
    slug: str,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> ModuleResponse:
    try:
        module = await service.get_module(session, actor, slug)
    except DomainError as error:
        raise_http(error)
    return ModuleResponse.model_validate(module)


@router.patch("/{slug}", response_model=ModuleResponse)
async def update_module(
    slug: str,
    body: ModuleUpdateRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> ModuleResponse:
    kwargs: dict = {
        "display_name": body.display_name,
        "requires_approval": body.requires_approval,
        "is_active": body.is_active,
        "max_rejections": body.max_rejections,
        "expire_pending": body.expire_pending,
    }
    if body.clear_pending_expiry_days:
        kwargs["pending_expiry_days"] = None
    elif "pending_expiry_days" in body.model_fields_set:
        kwargs["pending_expiry_days"] = body.pending_expiry_days
    try:
        module = await service.update_module(session, actor, slug, **kwargs)
    except DomainError as error:
        raise_http(error)
    return ModuleResponse.model_validate(module)


@router.get("/{slug}/steps", response_model=list[ModuleStepResponse])
async def list_steps(
    slug: str,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[ModuleStepResponse]:
    try:
        steps = await service.list_steps(session, actor, slug)
    except DomainError as error:
        raise_http(error)
    return [ModuleStepResponse.model_validate(s) for s in steps]


@router.put("/{slug}/steps", response_model=list[ModuleStepResponse])
async def replace_steps(
    slug: str,
    body: ModuleStepReplaceRequest,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> list[ModuleStepResponse]:
    try:
        steps = await service.replace_steps(
            session,
            actor,
            slug,
            [step.model_dump() for step in body.steps],
        )
    except DomainError as error:
        raise_http(error)
    return [ModuleStepResponse.model_validate(s) for s in steps]


@router.post("/{slug}/retire", response_model=ModuleResponse)
async def retire_module(
    slug: str,
    actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_db),
) -> ModuleResponse:
    try:
        module = await service.retire_module(session, actor, slug)
    except DomainError as error:
        raise_http(error)
    return ModuleResponse.model_validate(module)
