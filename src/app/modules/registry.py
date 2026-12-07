from __future__ import annotations

from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import DomainError
from app.modules.cars import CarsModuleHandler


class ModuleHandler(Protocol):
    slug: str

    @property
    def payload_schema_version(self) -> int: ...

    async def open_payload(
        self,
        session: AsyncSession,
        *,
        request_type: str,
        record_id: int | None,
        payload: dict | None,
    ) -> tuple[dict | None, int | None, dict]:
        """Return (old_data, base_record_version, new_data)."""

    def validate_payload(self, new_data: dict[str, Any], request_type: str) -> None: ...

    async def unique_key(self, session: AsyncSession, new_data: dict[str, Any]) -> str: ...

    async def lock_and_check_target(
        self,
        session: AsyncSession,
        *,
        request_type: str,
        record_id: int | None,
        base_record_version: int | None,
    ) -> Any: ...

    async def assert_unique_key_free(
        self,
        session: AsyncSession,
        *,
        unique_key: str,
        request_type: str,
        record_id: int | None,
    ) -> None: ...

    async def apply_write(
        self,
        session: AsyncSession,
        *,
        request_type: str,
        module_id: int,
        record_id: int | None,
        base_record_version: int | None,
        new_data: dict[str, Any],
        actor_id: int,
        unique_key: str,
    ) -> int: ...

    async def apply_request_write(
        self,
        session: AsyncSession,
        *,
        request: Any,
        approver_id: int,
    ) -> int: ...

    async def assess_approval_target(
        self, session: AsyncSession, request: Any
    ) -> tuple[str, str | None]: ...


_HANDLERS: dict[str, ModuleHandler] = {
    CarsModuleHandler.slug: CarsModuleHandler(),
}


def get_handler(slug: str) -> ModuleHandler:
    handler = _HANDLERS.get(slug)
    if handler is None:
        raise DomainError(f"Unknown module: {slug}", status_code=404)
    return handler


def registered_slugs() -> frozenset[str]:
    return frozenset(_HANDLERS)
