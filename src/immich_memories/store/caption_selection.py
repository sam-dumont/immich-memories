"""Reuse a complete SmolVLM caption before an explicitly chosen LLM's description."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from immich_memories.analysis.captions.contract import (
    DESCRIPTION_MODEL,
    DESCRIPTION_SOURCE,
    DescriptionEnvelope,
    validate_envelope,
)
from immich_memories.analysis.captions.identity import LLM_DESCRIPTION_SOURCE
from immich_memories.analysis.captions.outcomes import mark_states
from immich_memories.db import Store
from immich_memories.db.tables import description_fields, description_unavailable, descriptions
from immich_memories.store.batches import id_in, in_chunks


@dataclass(frozen=True)
class SelectedCaption:
    model: str
    envelope: DescriptionEnvelope


def selected_captions(
    connection: Connection, asset_ids: Sequence[str], model: str
) -> dict[str, SelectedCaption]:
    """Choose one complete row pair per picture; never mix fields between producers."""
    wanted = list(dict.fromkeys(asset_ids))
    return _complete_rows(connection, wanted, model, LLM_DESCRIPTION_SOURCE) | _complete_rows(
        connection, wanted, DESCRIPTION_MODEL, DESCRIPTION_SOURCE
    )


def _complete_rows(
    connection: Connection, wanted: Sequence[str], model: str, source: str
) -> dict[str, SelectedCaption]:
    d, f = descriptions, description_fields
    texts: dict[str, Any] = {}
    fields: dict[str, dict[str, Any]] = {}
    for chunk in in_chunks(connection, wanted):
        rows = connection.execute(
            sa.select(d.c.asset_id, d.c.text, f.c.field, f.c.value)
            .select_from(
                d.outerjoin(f, sa.and_(d.c.asset_id == f.c.asset_id, d.c.model == f.c.model))
            )
            .where(d.c.model == model, d.c.source == source, id_in(connection, d.c.asset_id, chunk))
        )
        for asset_id, text, field, value in rows:
            texts[str(asset_id)] = text
            fields.setdefault(str(asset_id), {})[str(field)] = value
    selected = {}
    for asset_id, text in texts.items():
        if set(fields[asset_id]) != {"setting"}:
            continue
        try:
            envelope = validate_envelope({"description": text} | fields[asset_id])
        except (TypeError, ValueError):
            continue
        selected[asset_id] = SelectedCaption(model, envelope)
    return selected


@dataclass(frozen=True)
class CaptionClaims:
    """Pictures the caption pass must leave alone, and why."""

    # Rows that contradict each other or cannot be read: a store repair, never a caption.
    conflicting: frozenset[str] = frozenset()
    # The caption model already answered it could not describe the picture.
    undescribable: frozenset[str] = frozenset()


def caption_claims(
    store: Store,
    asset_ids: Sequence[str],
    model: str,
    *,
    preview_for: Callable[[str], bytes] | None = None,
) -> CaptionClaims:
    """Refuse partial rows before paying for a caption that cannot be inserted.

    With `preview_for`, an unavailable mark is read for what it is: the model's verdict on
    the current preview leaves the picture uncaptioned and in the film (#3221), and a mark
    bound to a preview the picture no longer has is history the next caption replaces
    (#3177). Neither is a conflict.
    """
    wanted = list(dict.fromkeys(asset_ids))
    touched: set[str] = set()
    with store.connect() as connection:
        for chunk in in_chunks(connection, wanted):
            for table in (descriptions, description_fields, description_unavailable):
                touched.update(
                    connection.execute(
                        sa.select(table.c.asset_id).where(
                            table.c.model == model, id_in(connection, table.c.asset_id, chunk)
                        )
                    ).scalars()
                )
        if preview_for is None or model != DESCRIPTION_MODEL or not touched:
            return CaptionClaims(conflicting=frozenset(touched))
        marks = mark_states(connection, sorted(touched), preview_for)
    return CaptionClaims(
        conflicting=frozenset(touched - marks.stale - marks.verdicts),
        undescribable=marks.verdicts,
    )
