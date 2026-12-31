"""A film with effects plays every shot the film without them has, and as long."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from immich_memories.analysis.film.straight_cuts import seconds_on_screen, without_fades
from immich_memories.processing.join_policy import ShotFacts

DAY = datetime(2024, 5, 1, 12)


def _shot(name: str, kind: str = "still", seconds: float = 4.0, **more) -> dict:
    return {"asset_id": name, "kind": kind, "seconds": seconds, "slot": (name,), **more}


def _days(shots, hours: float = 24.0) -> dict:
    return {s["asset_id"]: ShotFacts(DAY + timedelta(hours=hours * n)) for n, s in enumerate(shots)}


@pytest.mark.parametrize("hours", [0.01, 3.0, 24.0, 24.0 * 40])
@pytest.mark.parametrize("mode", ["smart", "crossfade"])
def test_photos_run_exactly_as_long_as_they_did_with_their_fades(hours: float, mode: str):
    from immich_memories.analysis.dynamic.cut import join_overlaps

    shots = [_shot(name) for name in "abcdef"]
    facts = _days(shots, hours)
    faded = seconds_on_screen(shots) - sum(join_overlaps(list(facts.values()), mode, 0.5))

    cut = without_fades(shots, facts, mode, 0.5)

    assert [shot["asset_id"] for shot in cut] == list("abcdef")
    assert seconds_on_screen(cut) == pytest.approx(faded)


def test_a_film_that_cut_straight_already_keeps_its_lengths():
    shots = [_shot(name) for name in "abc"]

    assert without_fades(shots, _days(shots), "cut", 0.5) == shots


def test_no_word_is_cut_off():
    talks = {"start_time": 3.0, "end_time": 9.0, "speech_regions": [[3.2, 8.9]]}
    shots = [_shot("a"), _shot("b", "video", 6.0, **talks), _shot("c")]

    video = without_fades(shots, _days(shots), "smart", 0.5)[1]

    assert video["start_time"] == pytest.approx(3.2)
    assert video["end_time"] == pytest.approx(8.9)
    assert video["seconds"] == pytest.approx(5.7)


def test_a_quiet_video_loses_the_same_on_both_sides():
    quiet = {"start_time": 3.0, "end_time": 9.0, "speech_regions": []}
    shots = [_shot("a"), _shot("b", "video", 6.0, **quiet), _shot("c")]

    video = without_fades(shots, _days(shots), "smart", 0.5)[1]

    assert (video["start_time"], video["end_time"]) == pytest.approx((3.5, 8.5))


def test_a_video_whose_sound_nobody_could_read_stays_whole():
    shots = [_shot("a"), _shot("b", "video", 6.0, start_time=0.0), _shot("c")]

    assert without_fades(shots, _days(shots), "smart", 0.5)[1] == shots[1]


def test_a_live_photo_still_starts_where_it_did():
    live = {"start_time": 0.0, "end_time": 5.0, "speech_regions": []}
    shots = [_shot("a"), _shot("b", "live-motion", 5.0, **live), _shot("c")]

    played = without_fades(shots, _days(shots), "smart", 0.5)[1]

    assert (played["start_time"], played["seconds"]) == pytest.approx((0.0, 4.0))


def test_a_shared_screen_is_one_shot():
    pair = [_shot("b") | {"slot": ("b", "c")}, _shot("c") | {"slot": ("b", "c")}]
    shots = [_shot("a"), *pair, _shot("d")]
    facts = _days(shots, 3.0)

    cut = without_fades(shots, facts, "smart", 0.5)

    assert [shot["seconds"] for shot in cut] == pytest.approx([3.75, 3.5, 3.5, 3.75])


@pytest.mark.parametrize("mode", ["smart", "crossfade", "cut"])
def test_a_period_with_nothing_worth_a_film_stays_empty(mode):
    assert without_fades([], {}, mode, 0.5) == []
