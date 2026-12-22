"""A picture the caption model could not describe stays in the film, uncaptioned.

An unavailable mark is the caption model's verdict on one preview, not damage: the
picture is not captioned again, not dropped, and selected on its other evidence. Only
caption rows that contradict each other still need a store repair.
"""

from __future__ import annotations

import io
import json
import logging

from PIL import Image

from immich_memories.analysis.captions.contract import DESCRIPTION_MODEL, DESCRIPTION_SOURCE
from immich_memories.analysis.captions.outcomes import (
    digest,
    make_unavailable,
    remember_unavailable,
)
from immich_memories.analysis.captions.wire import request_bytes, tile_preview
from immich_memories.analysis.preparation.pixels import PRODUCER_KEY
from immich_memories.config.models.editorial import EditorialConfig
from immich_memories.store.asset_annotations import AssetAnnotationFactRepository
from tests.annotation_rows import add_rows, annotation_store, count_rows, read_rows
from tests.test_editorial_preparation import preview, run, successful_ports


def _looping_attempt(image: bytes) -> dict:
    """The caption model repeating one digit until its token cap."""
    raw = '{"description": "1' + "0" * 400
    return {
        "envelope": None,
        "error": "invalid:model finish reason is 'length'",
        "elapsed_seconds": 0.5,
        "finish_reason": "length",
        "completion_tokens": 140,
        "prompt_tokens": 30,
        "raw_sha256": digest(raw.encode()),
        "raw_content": raw,
        "request_sha256": digest(request_bytes(image)),
        "image_sha256": digest(image),
    }


def _mark(store, asset_id: str = "aa1") -> dict:
    image = tile_preview(preview())
    row = make_unavailable(
        asset_id, preview(), [_looping_attempt(image)] * 2, written_at="2024-01-03T00:00:00Z"
    )
    remember_unavailable(store, row, preview())
    return row


def _differently_encoded_tile() -> bytes:
    """The same preview tiled by another JPEG encoder build: other bytes, same picture."""
    with Image.open(io.BytesIO(preview())) as source:
        image = source.convert("RGB")
        image.thumbnail((400, 400))
        out = io.BytesIO()
        image.save(out, "JPEG", quality=89)
    return out.getvalue()


def _captioned(calls) -> set[str]:
    return {asset_id for name, ids in calls if name == "captions" for asset_id in ids}


def test_a_marked_picture_is_neither_captioned_again_nor_dropped(tmp_path, caplog):
    store = annotation_store()
    _mark(store)
    calls = []
    with caplog.at_level(logging.INFO):
        result = run(tmp_path, ports=successful_ports(calls), fetch_preview=lambda _: preview())
    assert _captioned(calls) == {"bb2"}
    assert result.complete and not result.dropped_sources
    assert "caption model could not describe 1 picture" in caplog.text
    assert "leave the film" not in caplog.text
    assert count_rows(store, "description_unavailable") == 1


def test_a_mark_written_while_this_pass_ran_is_a_verdict_not_a_conflict(tmp_path):
    """Another process marks the picture between this pass's count and its captions."""
    calls = []
    ports = successful_ports(calls)
    heads = ports.heads

    def heads_then_a_concurrent_mark(**kwargs):
        # WHY: the second process's caption pass, landing while this one runs.
        if not count_rows(kwargs["store"], "description_unavailable"):
            _mark(kwargs["store"])
        return heads(**kwargs)

    ports = type(ports)(
        captions=ports.captions,
        heads=heads_then_a_concurrent_mark,
        detectors=ports.detectors,
        clip_frames=ports.clip_frames,
    )
    result = run(tmp_path, ports=ports, fetch_preview=lambda _: preview())
    assert _captioned(calls) == {"bb2"}
    assert result.complete and not result.dropped_sources


def test_a_mark_whose_tile_bytes_drifted_is_still_the_verdict_on_that_preview(tmp_path):
    """Re-tiling the same preview gives other JPEG bytes on another build: not damage."""
    store = annotation_store()
    row = make_unavailable(
        "aa1",
        preview(),
        [_looping_attempt(tile_preview(preview()))] * 2,
        written_at="2024-01-03T00:00:00Z",
    )
    drifted = _differently_encoded_tile()
    add_rows(
        store,
        "description_unavailable",
        row
        | {
            "image_sha256": digest(drifted),
            "request_sha256": digest(request_bytes(drifted)),
            "request_json": request_bytes(drifted).decode(),
            "attempts_json": json.dumps([_looping_attempt(drifted)] * 2, sort_keys=True),
        },
    )
    calls = []
    result = run(tmp_path, ports=successful_ports(calls), fetch_preview=lambda _: preview())
    assert _captioned(calls) == {"bb2"}
    assert result.complete and not result.dropped_sources


def test_a_mark_beside_caption_rows_still_needs_a_store_repair(tmp_path):
    store = annotation_store()
    _mark(store)
    add_rows(
        store,
        "descriptions",
        {
            "asset_id": "aa1",
            "model": DESCRIPTION_MODEL,
            "text": "A dog.",
            "source": DESCRIPTION_SOURCE,
        },
    )
    calls = []
    result = run(tmp_path, ports=successful_ports(calls), fetch_preview=lambda _: preview())
    assert "aa1" not in _captioned(calls)
    assert "store repair is required" in result.dropped_sources["aa1"]


def test_a_malformed_mark_still_needs_a_store_repair(tmp_path):
    store = annotation_store()
    row = make_unavailable(
        "aa1",
        preview(),
        [_looping_attempt(tile_preview(preview()))] * 2,
        written_at="2024-01-03T00:00:00Z",
    )
    add_rows(store, "description_unavailable", row | {"attempts_json": "[{"})
    calls = []
    result = run(tmp_path, ports=successful_ports(calls), fetch_preview=lambda _: preview())
    assert "aa1" not in _captioned(calls)
    assert "store repair is required" in result.dropped_sources["aa1"]


def test_the_marked_picture_reads_with_no_caption_and_its_other_facts(tmp_path):
    store = annotation_store()
    _mark(store)
    run(tmp_path, ports=successful_ports([]), fetch_preview=lambda _: preview())
    batch = AssetAnnotationFactRepository(
        store,
        description_model=DESCRIPTION_MODEL,
        head_versions=EditorialConfig().head_versions,
        pixel_producer_key=PRODUCER_KEY,
    ).facts_for(("aa1", "bb2"))
    facts = batch.as_mapping()
    assert not batch.unavailable_asset_ids
    assert facts["aa1"].description is None and facts["aa1"].heads
    assert facts["bb2"].description == "People sit together."
    assert [r["asset_id"] for r in read_rows(store, "description_unavailable")] == ["aa1"]
