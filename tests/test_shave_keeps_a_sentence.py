"""A video that has to give half a second gives the quiet around its last sentence first (#3430)."""

from __future__ import annotations

import pytest

from immich_memories.analysis.structure.record import shave_content_duration

SENTENCE = [6.5, 9.8]


def _video(name: str = "talk", start: float = 0.0, seconds: float = 10.0, *speech) -> dict:
    return {
        "kind": "video",
        "asset_id": name,
        "start_time": start,
        "seconds": seconds,
        "end_time": start + seconds,
        "raw_seconds": 30.0,
        "speech_regions": [list(region) for region in speech or [SENTENCE]],
    }


def _plays(video: dict) -> tuple[float, float]:
    assert video["end_time"] == video["start_time"] + video["seconds"]
    return video["start_time"], video["end_time"]


def test_the_quiet_after_the_sentence_goes_first_and_then_the_quiet_before_it() -> None:
    video = _video()

    shave_content_duration([video], 9.5, placed={"talk"})

    assert _plays(video) == pytest.approx((0.5, 9.8))


def test_a_video_the_owner_cut_keeps_its_start() -> None:
    video = _video()

    shave_content_duration([video], 9.5)

    assert _plays(video) == (0.0, 6.5)


def test_the_start_stays_out_of_an_earlier_sentence() -> None:
    video = _video("talk", 0.0, 10.0, [0.2, 3.0], SENTENCE)

    shave_content_duration([video], 9.0, placed={"talk"})

    start, end = _plays(video)
    assert not 0.2 < start < 3.0
    assert end in (6.5, 9.8)


def test_a_film_with_no_room_for_the_sentence_still_fits() -> None:
    first, second = (_video(name, 0.0, 10.0, [4.5, 9.8]) for name in ("first", "second"))

    shave_content_duration([first, second], 7.0, placed={"first", "second"})

    assert first["seconds"] + second["seconds"] <= 7.0


def test_a_video_that_ends_in_the_quiet_is_cut_as_before() -> None:
    kept, before = _video("talk", 0.0, 10.0, [1.0, 4.0]), _video("talk", 0.0, 10.0, [1.0, 4.0])

    shave_content_duration([kept], 7.0, placed={"talk"})
    shave_content_duration([before], 7.0)

    assert kept == before
