"""An invented library, banked the way a real `prepare` leaves it."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from immich_memories.analysis.captions.contract import DESCRIPTION_SOURCE
from immich_memories.config.models.editorial import EditorialConfig
from immich_memories.db import open_store
from immich_memories.store.editorial_preparation import remember_assets
from tests.annotation_rows import add_rows

_EDITORIAL = EditorialConfig()
Shot = tuple[str, datetime, str]


def bank_prepared(shots: Sequence[Shot]) -> None:
    """Bank every fact a first pass leaves behind for `shots`: (asset id, taken at, caption)."""
    store = open_store()
    add_rows(
        store,
        "annotation_assets",
        *({"asset_id": i, "taken_at": at.isoformat(), "media_kind": "photo"} for i, at, _ in shots),
    )
    ids = [i for i, _, _ in shots]
    add_rows(
        store,
        "descriptions",
        *(
            {
                "asset_id": i,
                "model": _EDITORIAL.description_model,
                "text": c,
                "source": DESCRIPTION_SOURCE,
            }
            for i, _, c in shots
        ),
    )
    # Every other fact a first pass banks, so the window reads as prepared (#3204).
    add_rows(
        store,
        "description_fields",
        *(
            {
                "asset_id": i,
                "model": _EDITORIAL.description_model,
                "field": "setting",
                "value": "a park",
            }
            for i in ids
        ),
    )
    add_rows(
        store,
        "head_facts",
        *(
            {"asset_id": i, "head": head, "version": version, "label": label, "confidence": 0.9}
            for i in ids
            for head, version in _EDITORIAL.head_versions.items()
            # The document head names the picture's kind; the pool keeps photographs.
            for label in ["photograph" if head == "doc_docling" else "no"]
        ),
    )
    pixels = _EDITORIAL.pixel_producer_key
    add_rows(
        store,
        "pixel_facts_thresholds",
        {"name": "sharpness_p10", "value": 10.0, "producer_key": pixels, "n": 1},
    )
    add_rows(
        store,
        "pixel_facts",
        *(
            {
                "asset_id": i,
                "producer_key": pixels,
                "sharpness": 50.0,
                "brightness": 120.0,
                "contrast": 40.0,
                "dark_fraction": 0.1,
                "bright_fraction": 0.1,
            }
            for i in ids
        ),
    )
    # These rows stand in for a real `prepare`, which is the only path that ever confirms
    # this (#2044); without it a fresh store defaults to the safe, account-scoped read and
    # every test below would need a household-capable fake client just to run `--ask`.
    remember_assets(store, [])
