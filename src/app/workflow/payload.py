from __future__ import annotations

import json
from typing import Any

from fastapi import status

from app.core.config import get_settings
from app.core.errors import DomainError


def assert_payload_size(payload: dict[str, Any] | None) -> None:
    if payload is None:
        return
    encoded = json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")
    limit = get_settings().payload_max_bytes
    if len(encoded) > limit:
        raise DomainError(
            f"Payload exceeds limit of {limit} bytes",
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        )


def reject_reserved_keys(payload: dict[str, Any] | None) -> None:
    if payload is None:
        return
    bad = {"deleted_at", "deleted_by_id"}.intersection(payload)
    if bad:
        raise DomainError("A payload may not set deleted_at or deleted_by_id")
