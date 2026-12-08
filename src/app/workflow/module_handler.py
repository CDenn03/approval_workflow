from __future__ import annotations

from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.workflow.requests.models import ApprovalRequest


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

    def validate_payload(self, new_data: dict[str, Any]) -> None: ...

    async def unique_key(
        self, session: AsyncSession, new_data: dict[str, Any]
    ) -> str: ...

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
    ) -> int: ...

    async def apply_request_write(
        self,
        session: AsyncSession,
        *,
        request: ApprovalRequest,
        approver_id: int,
    ) -> int: ...

    async def assess_approval_target(
        self, session: AsyncSession, request: ApprovalRequest
    ) -> tuple[str, str | None]: ...
