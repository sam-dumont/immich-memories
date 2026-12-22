"""Exact compact-caption image and request bytes shared by acquisition and audit."""

from __future__ import annotations

import base64
import io
import json

from PIL import Image

from immich_memories.analysis.captions.contract import (
    API_MODEL,
    LOOP_GUARD,
    MAX_OUTPUT_TOKENS,
    PROMPT,
    REPETITION_PENALTY,
    RESPONSE_SCHEMA,
)


def request_payload(
    image: bytes, *, api_model: str = API_MODEL, guarded: bool = False
) -> dict[str, object]:
    """The caption request; `guarded` adds the loop guard for a retry after a loop."""
    payload: dict[str, object] = {
        "model": api_model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/jpeg;base64," + base64.b64encode(image).decode(),
                            "detail": "high",
                        },
                    },
                ],
            }
        ],
        "max_tokens": MAX_OUTPUT_TOKENS,
        "temperature": 0.0,
        "repetition_penalty": REPETITION_PENALTY,
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "compact_asset_description",
                "strict": True,
                "schema": RESPONSE_SCHEMA,
            },
        },
    }
    return payload | (LOOP_GUARD if guarded else {})


def tile_preview(preview: bytes) -> bytes:
    with Image.open(io.BytesIO(preview)) as source:
        image = source.convert("RGB")
        image.thumbnail((400, 400), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=90, optimize=True)
    return buffer.getvalue()


def request_bytes(image: bytes, *, guarded: bool = False) -> bytes:
    return json.dumps(request_payload(image, guarded=guarded)).encode()
