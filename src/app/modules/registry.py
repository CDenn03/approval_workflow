from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cars.handler import CarsModuleHandler
from app.core.errors import DomainError
from app.modules.models import Module
from app.workflow.module_handler import ModuleHandler

_HANDLERS: dict[str, ModuleHandler] = {
    CarsModuleHandler.slug: CarsModuleHandler(),
}


def get_handler(slug: str) -> ModuleHandler:
    handler = _HANDLERS.get(slug)
    if handler is None:
        raise DomainError(f"Unknown module: {slug}", status_code=404)
    return handler


async def validate_module_registry(session: AsyncSession) -> None:
    rows = dict((await session.execute(select(Module.slug, Module.deleted_at))).all())
    missing_rows = _HANDLERS.keys() - rows.keys()
    missing_handlers = {
        slug for slug, deleted_at in rows.items()
        if deleted_at is None and slug not in _HANDLERS
    }
    problems = []
    if missing_rows:
        problems.append(f"missing database rows for {', '.join(sorted(missing_rows))}")
    if missing_handlers:
        problems.append(f"missing handlers for {', '.join(sorted(missing_handlers))}")
    if problems:
        raise RuntimeError("Module registry mismatch: " + "; ".join(problems))
