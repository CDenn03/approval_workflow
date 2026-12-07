from __future__ import annotations

from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import DomainError
from app.modules.cars import CarsModuleHandler


class ModuleHandler(Protocol):
    slug: str
    payload_schema_version: int

    async def open_payload(
        self,
        session: AsyncSession,
        *,
        request_type: str,
        record_id: int | None,
        payload: dict | None,
    ) -> tuple[dict | None, int | None, dict]:
        """Return (old_data, base_record_version, new_data)."""


_HANDLERS: dict[str, ModuleHandler] = {
    CarsModuleHandler.slug: CarsModuleHandler(),
}


def get_handler(slug: str) -> ModuleHandler:
    handler = _HANDLERS.get(slug)
    if handler is None:
        raise DomainError(f"Unknown module: {slug}", status_code=404)
    return handler
