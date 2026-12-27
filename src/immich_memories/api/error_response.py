"""What an unsuccessful Immich response says, read the same way whatever shape its body has."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from immich_memories.security import sanitize_error_message


@dataclass(frozen=True)
class ApiErrorDetails:
    """Normalized diagnostics from an unsuccessful Immich response."""

    message: str
    status_code: int
    correlation_id: str | None
    body: dict[str, Any] | list[Any] | str | None


def _message_from_body(body: Any) -> str | None:
    if isinstance(body, str):
        return body.strip() or None
    if isinstance(body, list):
        parts = [part for item in body if (part := _message_from_body(item))]
        return "; ".join(parts) or None
    if isinstance(body, dict):
        for key in ("message", "error"):
            if key in body and (message := _message_from_body(body[key])):
                return message
    return None


def parse_error_response(response: httpx.Response) -> ApiErrorDetails:
    """Normalize supported Immich error bodies without copying request metadata."""
    try:
        body: dict[str, Any] | list[Any] | str | None = response.json()
    except (ValueError, TypeError):
        body = response.text.strip() or None
    return ApiErrorDetails(
        message=sanitize_error_message(_message_from_body(body) or f"HTTP {response.status_code}"),
        status_code=response.status_code,
        correlation_id=response.headers.get("X-Correlation-ID"),
        body=body,
    )
