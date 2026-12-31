"""What a NAS install can refuse on its own: its own films, stub clips, runaway clips, screens."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from immich_memories.analysis.clips.budget import (
    MOTION_CAP_SECONDS,
)
from immich_memories.analysis.clips.speech import resolve_speech_cuts
from immich_memories.analysis.corpus.generated_provenance import generated_source_ids
from immich_memories.analysis.facts.carrier_eligibility import excluded_carrier_sources
from immich_memories.analysis.reading.source_gate import screen_document_rejections
from immich_memories.shot_lengths import MIN_MOTION_SECONDS
from immich_memories.tracking.models import RunMetadata
from immich_memories.tracking.run_database import RunDatabase


def _line(asset_id, *, heads=(), description="", text=""):
    return SimpleNamespace(asset_id=asset_id, heads=heads, description=description, text=text)


def _batch(*lines):
    return SimpleNamespace(lines=list(lines))


def test_a_phone_screenshot_is_refused_as_a_source_not_only_as_a_carrier():
    """The pixel size is a metadata fact, so it answers with or without the caption seat."""
    batch = _batch(
        _line(
            "shot",
            heads=(("doc_docling", "photograph"),),
            text="2024-02-01 | resolution:1170x2532",
        ),
        _line(
            "photo",
            heads=(("doc_docling", "photograph"),),
            text="2024-02-01 | resolution:4032x3024",
        ),
    )
    assert screen_document_rejections(batch) == {"shot": "screenshot-resolution"}


def test_a_star_keeps_a_stage_photo_but_only_an_explicit_pin_keeps_a_phone_screenshot():
    lines = {
        "stage": "screen=yes | resolution:4032x3024",
        "screen": "screen=yes | resolution:2532x1170",
        "pinned": "resolution:1170x2532",
    }
    batch = _batch(*(_line(k, text=v, heads=(("screen", "yes"),)) for k, v in lines.items()))
    expected = {"screen": "screenshot-resolution"}
    assert screen_document_rejections(batch, starred=set(lines), protected={"pinned"}) == expected
    assert excluded_carrier_sources(lines, starred=set(lines), protected={"pinned"}) == expected


def test_a_video_the_same_size_as_a_phone_screen_is_not_a_screenshot():
    batch = _batch(_line("clip", text="2024-02-01 | VIDEO 4.0 s | resolution:1170x2532"))
    assert screen_document_rejections(batch) == {}


def test_the_document_head_still_answers_first():
    batch = _batch(
        _line("scan", heads=(("doc_docling", "table"),), text="2024-02-01 | resolution:1170x2532")
    )
    assert screen_document_rejections(batch) == {"scan": "screen-docling:table"}


def test_our_own_uploaded_films_are_named_by_the_tag_and_by_the_receipts():
    runs = RunDatabase()
    for run_id, asset_id in [("r1", "uploaded"), ("r2", None), ("r3", "  "), ("r4", "uploaded")]:
        runs.save_run(
            RunMetadata(
                run_id=run_id,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
                status="completed",
                immich_asset_id=asset_id,
            )
        )
    assert runs.delivered_asset_ids() == frozenset({"uploaded"})
    assert generated_source_ids(tagged=lambda: ["tagged"]) == frozenset({"tagged", "uploaded"})


def test_a_library_with_no_receipts_still_reads_the_tag():
    assert generated_source_ids(tagged=lambda: ["tagged"]) == frozenset({"tagged"})


def test_a_server_that_refuses_the_tag_query_leaves_the_receipts_answering():
    def refused():
        raise OSError("no tag scope on this key")

    assert generated_source_ids(tagged=refused) == frozenset()


def _video(asset_id, seconds, regions=()):
    return {
        "asset_id": asset_id,
        "kind": "video",
        "seconds": min(seconds, MOTION_CAP_SECONDS),
        "raw_seconds": seconds,
        "start_time": 0.0,
        "speech_regions": list(regions),
    }


def test_a_clip_finishing_its_sentence_stops_at_twice_the_motion_cap():
    """The speech-safe end used to follow one utterance to the end of a 17-second source."""
    [out] = resolve_speech_cuts([_video("long", 30.0)], lambda _a: [(0.0, 12.0)], buffer=0.0)
    assert out["seconds"] == pytest.approx(2 * MOTION_CAP_SECONDS)


def test_a_run_of_speech_longer_than_any_exchange_does_not_stretch_the_cut():
    """A crowd or a PA read as one utterance is no sentence to finish (#2090): the cut keeps
    the hold it had instead of following the noise out to twice the motion cap."""
    [out] = resolve_speech_cuts([_video("crowd", 30.0)], lambda _a: [(0.0, 25.0)], buffer=0.0)
    assert out["seconds"] == pytest.approx(MOTION_CAP_SECONDS)


def test_a_clip_whose_sentence_ends_early_is_not_stretched_to_the_cap():
    [out] = resolve_speech_cuts([_video("short", 30.0)], lambda _a: [(0.0, 7.5)], buffer=0.0)
    assert out["seconds"] == pytest.approx(7.5)


def test_the_admission_floor_is_two_seconds():
    assert MIN_MOTION_SECONDS == 2.0
