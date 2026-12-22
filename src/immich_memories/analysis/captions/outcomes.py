"""Account for bounded invalid caption completions without inventing a description."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from immich_memories.analysis.captions.contract import (
    DESCRIPTION_MODEL,
    DESCRIPTION_SOURCE,
    MAX_OUTPUT_TOKENS,
    TILE_VERSION,
    validate_envelope,
)
from immich_memories.analysis.captions.wire import request_bytes, tile_preview
from immich_memories.db import Store, to_db
from immich_memories.db.tables import description_fields, description_unavailable, descriptions
from immich_memories.store.batches import id_in, in_chunks

VERSION = "caption-unavailable-v1"
COLUMNS = (
    "asset_id",
    "model",
    "source",
    "version",
    "producer_key",
    "preview_sha256",
    "image_sha256",
    "request_sha256",
    "request_json",
    "attempts_json",
    "written_at",
)


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def producer_key() -> str:
    return digest(
        json.dumps(
            {
                "wire": request_bytes(b"").decode(),
                "description_model": DESCRIPTION_MODEL,
                "description_source": DESCRIPTION_SOURCE,
                "tile_version": TILE_VERSION,
            },
            sort_keys=True,
        ).encode()
    )


def cached_preview(cache_path: Path, asset_id: str) -> bytes:
    """Read the native cache layout without its LRU timestamp mutation."""
    subdir = asset_id[:2] if len(asset_id) >= 2 else "00"
    return (cache_path / subdir / f"{asset_id}_preview.jpg").read_bytes()


_ATTEMPT_FIELDS = frozenset(
    {
        "envelope",
        "error",
        "elapsed_seconds",
        "finish_reason",
        "completion_tokens",
        "prompt_tokens",
        "raw_sha256",
        "raw_content",
        "request_sha256",
        "image_sha256",
    }
)


def _bounded_token_counts(row: Mapping[str, Any]) -> bool:
    return (
        all(
            type(row[key]) is int and row[key] >= 0
            for key in ("completion_tokens", "prompt_tokens")
        )
        and 0 < row["completion_tokens"] <= MAX_OUTPUT_TOKENS
    )


def _measured_elapsed(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (float, int))
        and math.isfinite(value)
        and value >= 0
    )


def _valid_envelope_text(content: str) -> bool:
    try:
        validate_envelope(json.loads(content))
    except (ValueError, TypeError):
        return False
    return True


def _invalid_model_completion(row: Mapping[str, Any]) -> bool:
    if set(row) != _ATTEMPT_FIELDS:
        return False
    content = row["raw_content"]
    if (
        row["envelope"] is not None
        or row["finish_reason"] not in {"stop", "length"}
        or not isinstance(content, str)
        or not content
        or digest(content.encode()) != row["raw_sha256"]
        or not isinstance(row["error"], str)
        or not (row["error"].startswith("invalid:") or row["error"] == "unparsed")
        or not _bounded_token_counts(row)
        or not _measured_elapsed(row["elapsed_seconds"])
    ):
        return False
    # A completion that stopped on its own and does parse is a success, not a failure.
    return row["finish_reason"] != "stop" or not _valid_envelope_text(content)


def bounded_invalid_attempts(attempts: Sequence[Mapping[str, Any]]) -> bool:
    """Only two actual invalid model completions are terminal; never transport errors."""
    return len(attempts) == 2 and all(_invalid_model_completion(row) for row in attempts)


def _asked_about(attempts: Sequence[Mapping[str, Any]], image: bytes) -> bool:
    """Every attempt sent this image, as the caption request or its loop-guarded retry."""
    asked = {digest(request_bytes(image)), digest(request_bytes(image, guarded=True))}
    return all(
        a["request_sha256"] in asked and a["image_sha256"] == digest(image) for a in attempts
    )


def make_unavailable(
    asset_id: str, preview: bytes, attempts: Sequence[Mapping[str, Any]], *, written_at: str
) -> dict[str, Any]:
    if not asset_id or not written_at or not bounded_invalid_attempts(attempts):
        raise ValueError("unavailable caption requires two bounded invalid model completions")
    image = tile_preview(preview)
    wire = request_bytes(image)
    if not _asked_about(attempts, image):
        raise ValueError("actual model request differs from failed caption input")
    return dict(
        zip(
            COLUMNS,
            (
                asset_id,
                DESCRIPTION_MODEL,
                DESCRIPTION_SOURCE,
                VERSION,
                producer_key(),
                digest(preview),
                digest(image),
                digest(wire),
                wire.decode(),
                json.dumps(list(attempts), sort_keys=True),
                written_at,
            ),
            strict=True,
        )
    )


def validate_unavailable(row: Mapping[str, Any], preview: bytes) -> None:
    if (
        set(row) != set(COLUMNS)
        or not row["asset_id"]
        or not isinstance(row["written_at"], str)
        or not row["written_at"].strip()
    ):
        raise ValueError("unavailable caption evidence shape is invalid")
    if (row["model"], row["source"], row["version"], row["producer_key"]) != (
        DESCRIPTION_MODEL,
        DESCRIPTION_SOURCE,
        VERSION,
        producer_key(),
    ):
        raise ValueError("unavailable caption producer identity differs")
    image = tile_preview(preview)
    wire = request_bytes(image)
    if (row["preview_sha256"], row["image_sha256"], row["request_sha256"], row["request_json"]) != (
        digest(preview),
        digest(image),
        digest(wire),
        wire.decode(),
    ):
        raise ValueError("unavailable caption preview/image/request binding differs")
    try:
        attempts = json.loads(row["attempts_json"])
    except (TypeError, ValueError) as exc:
        raise ValueError("unavailable caption attempts are malformed") from exc
    if (
        not isinstance(attempts, list)
        or not all(isinstance(a, dict) for a in attempts)
        or not bounded_invalid_attempts(attempts)
    ):
        raise ValueError("unavailable caption is not a bounded model failure")
    if not _asked_about(attempts, image):
        raise ValueError("actual failed model requests differ from recorded input")


@dataclass(frozen=True)
class MarkStates:
    """What each picture's unavailable mark means for the caption producer today."""

    # The caption model's answer on the preview the picture still has: no caption, ever.
    verdicts: frozenset[str] = frozenset()
    # Bound to a preview or producer the picture no longer has: it owes a caption again.
    stale: frozenset[str] = frozenset()
    # Contradicts caption rows, or cannot be read as a model failure: a store repair.
    damaged: frozenset[str] = frozenset()


def mark_states(
    connection: Connection, asset_ids: Sequence[str], preview_for: Callable[[str], bytes]
) -> MarkStates:
    """Sort the pictures' unavailable marks into verdicts, stale marks and damage.

    A mark is the model's verdict on one preview: two bounded invalid completions for
    the current producer, on the preview the picture has now. The tile and request bytes
    are not compared again: re-tiling the same preview on another JPEG encoder build gives
    other bytes, and that is not damage (#3221). A mark on an older preview or producer is
    history (#3177); a mark beside caption rows contradicts them.
    """
    table = description_unavailable
    rows: dict[str, dict[str, Any]] = {}
    for chunk in in_chunks(connection, sorted(set(asset_ids))):
        for found in connection.execute(
            sa.select(
                table.c.asset_id,
                table.c.source,
                table.c.version,
                table.c.producer_key,
                table.c.preview_sha256,
                table.c.attempts_json,
            ).where(table.c.model == DESCRIPTION_MODEL, id_in(connection, table.c.asset_id, chunk))
        ):
            rows[str(found.asset_id)] = dict(found._mapping)
    captioned = _captioned_ids(connection, list(rows))
    verdicts: set[str] = set()
    stale: set[str] = set()
    damaged: set[str] = set()
    for asset_id, row in rows.items():
        if asset_id in captioned or not _failed_twice(row):
            damaged.add(asset_id)
        elif row["producer_key"] != producer_key() or not _same_preview(
            asset_id, row["preview_sha256"], preview_for
        ):
            stale.add(asset_id)
        else:
            verdicts.add(asset_id)
    return MarkStates(frozenset(verdicts), frozenset(stale), frozenset(damaged))


def _failed_twice(row: Mapping[str, Any]) -> bool:
    if (row["source"], row["version"]) != (DESCRIPTION_SOURCE, VERSION):
        return False
    try:
        attempts = json.loads(row["attempts_json"])
    except (TypeError, ValueError):
        return False
    return (
        isinstance(attempts, list)
        and all(isinstance(a, dict) for a in attempts)
        and bounded_invalid_attempts(attempts)
    )


def _same_preview(asset_id: str, sha: str, preview_for: Callable[[str], bytes]) -> bool:
    try:
        return digest(preview_for(asset_id)) == sha
    except OSError:
        # No preview to caption from: nothing newer to judge the mark against.
        return True


def _captioned_ids(connection: Connection, asset_ids: list[str]) -> set[str]:
    found: set[str] = set()
    for table in (descriptions, description_fields):
        for chunk in in_chunks(connection, asset_ids):
            found.update(
                str(asset_id)
                for asset_id in connection.execute(
                    sa.select(table.c.asset_id).where(
                        id_in(connection, table.c.asset_id, chunk),
                        table.c.model == DESCRIPTION_MODEL,
                    )
                ).scalars()
            )
    return found


def forget_stale_marks(
    connection: Connection, asset_ids: Sequence[str], preview_sha256: str = ""
) -> None:
    """Drop the marks a new outcome replaces, inside the caller's write.

    With `preview_sha256`, only a mark bound to another preview goes: a mark for the same
    preview is a duplicate outcome, and the insert after this refuses it as before.
    """
    table = description_unavailable
    for chunk in in_chunks(connection, list(dict.fromkeys(asset_ids))):
        query = sa.delete(table).where(
            table.c.model == DESCRIPTION_MODEL, id_in(connection, table.c.asset_id, chunk)
        )
        if preview_sha256:
            query = query.where(table.c.preview_sha256 != preview_sha256)
        connection.execute(query)


def remember_unavailable(store: Store, row: Mapping[str, Any], preview: bytes) -> None:
    validate_unavailable(row, preview)
    # A fresh outcome replaces a mark left by an older preview in the same write (#3177);
    # a mark for this very preview is never overwritten.
    with store.begin() as connection:
        forget_stale_marks(connection, [str(row["asset_id"])], str(row["preview_sha256"]))
        connection.execute(
            sa.insert(description_unavailable).values(
                {**row, "written_at": to_db(row["written_at"])}
            )
        )
