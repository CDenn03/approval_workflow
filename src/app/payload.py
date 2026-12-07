from __future__ import annotations

import json
from typing import Any

from fastapi import status

from app.core.config import get_settings
from app.errors import DomainError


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
