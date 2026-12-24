"""Finding where a shaped song really goes quiet (#3134), on invented audio and scores."""

from __future__ import annotations

import json

import numpy as np
import pytest
import soundfile

from immich_memories.audio.audio_hops import RATE
from immich_memories.audio.quiet_part import find_quiet_part, record_quiet_part

# 4/4 at 120: bars of 2 s.
_BAR = 2.0
_EDGES = np.arange(0.0, 61.0, _BAR)


def _song(quiet: range = range(0), *, tune: float = 0.0, bass: float = 0.0) -> np.ndarray:
    """A minute of bass, tune and hiss; in the ``quiet`` bars each is ``tune``/``bass`` dB down."""
    time = np.arange(int(60 * RATE)) / RATE
    down = np.isin((time // _BAR).astype(int), quiet)
    low = 0.3 * np.sin(2 * np.pi * 70 * time) * np.where(down, 10 ** (-bass / 20), 1.0)
    middle = 0.1 * np.sin(2 * np.pi * 500 * time) * np.where(down, 10 ** (-tune / 20), 1.0)
    hiss = 0.001 * np.random.default_rng(1).standard_normal(time.size)
    return (low + middle + hiss).astype(np.float32)


@pytest.mark.parametrize(
    "drop", [{"tune": 4.0}, {"bass": 12.0}], ids=["tune and chords thin", "bass and kick stop"]
)
def test_a_drop_held_for_the_planned_length_is_found_where_it_really_is(drop):
    found = find_quiet_part(
        _song(range(10, 16), **drop), _EDGES, planned_start=23.0, planned_bars=6
    )

    assert found is not None
    assert (found.start, found.end) == (20.0, 32.0)


def test_the_found_times_leave_out_a_bar_at_the_edge_that_is_not_down():
    found = find_quiet_part(_song(range(11, 16), tune=6.0), _EDGES, 22.0, planned_bars=6)

    assert found is not None
    assert (found.start, found.end) == (22.0, 32.0)


@pytest.mark.parametrize(
    "song",
    [_song(), _song(range(12, 14), tune=8.0), _song(range(10, 18), tune=1.5)],
    ids=["even", "much shorter than planned", "too shallow"],
)
def test_no_drop_over_the_planned_length_is_no_quiet_part(song):
    assert find_quiet_part(song, _EDGES, planned_start=22.0, planned_bars=8) is None


def test_a_dip_far_from_the_planned_place_is_not_the_quiet_part():
    assert find_quiet_part(_song(range(4, 8), tune=8.0), _EDGES, 44.0, planned_bars=4) is None


def _take(tmp_path, song, *, plan, reason="", bars=()):
    audio, score = tmp_path / "flash_v0.wav", tmp_path / "flash_v0.abc"
    soundfile.write(audio, song, RATE)
    score.write_text("X:1\nM:4/4\nL:1/16\nQ:1/4=120\nK:C\nV: Ins\nC16|\n")
    shape = tmp_path / "flash_v0.shape.json"
    shape.write_text(json.dumps({"plan": plan, "reason": reason}))
    record = tmp_path / "song_map_v0.json"
    record.write_text(json.dumps({"map": {"bars": list(bars)} if bars else None}))
    record_quiet_part(audio, score, record)
    return json.loads(record.read_text()), json.loads(shape.read_text())


_QUIET_PLAN = [["intro", 2], ["build", 9], ["quiet", 4], ["peak", 12]]


def test_the_planned_and_the_found_times_are_kept_in_both_records(tmp_path):
    record, shape = _take(tmp_path, _song(range(10, 14), tune=6.0), plan=_QUIET_PLAN)

    assert record["quiet_part"] == shape["quiet_part"]
    assert record["quiet_part"]["planned"] == [22.0, 30.0]
    assert (record["quiet_part"]["found"]["start"], record["quiet_part"]["found"]["end"]) == (
        20,
        28,
    )


def test_the_bars_of_the_song_map_are_used_where_it_has_them(tmp_path):
    late = [{"downbeat": float(t) + 0.5} for t in _EDGES[:-1]]

    record, _ = _take(tmp_path, _song(range(10, 14), tune=6.0), plan=_QUIET_PLAN, bars=late)

    assert record["quiet_part"]["found"]["start"] == 20.5


def test_a_quiet_part_that_is_not_there_is_recorded_as_not_found(tmp_path):
    record, _ = _take(tmp_path, _song(), plan=_QUIET_PLAN)

    assert record["quiet_part"] == {"planned": [22.0, 30.0], "found": None}


@pytest.mark.parametrize(
    ("plan", "reason"),
    [([["intro", 2], ["build", 13], ["peak", 12]], ""), (_QUIET_PLAN, "Flash could not play it")],
    ids=["no quiet part planned", "the shaped score was not played"],
)
def test_nothing_is_looked_for_in_a_song_that_was_not_given_a_quiet_part(tmp_path, plan, reason):
    record, shape = _take(tmp_path, _song(range(10, 14), tune=6.0), plan=plan, reason=reason)

    assert "quiet_part" not in record and "quiet_part" not in shape


def test_an_unreadable_record_costs_nothing(tmp_path):
    (tmp_path / "flash_v0.shape.json").write_text("not json")

    record_quiet_part(tmp_path / "gone.wav", tmp_path / "flash_v0.abc", tmp_path / "gone.json")
