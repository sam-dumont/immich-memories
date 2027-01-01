"""How far the music steps back before the biggest moment (#3134), on invented audio and scores."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio import song_map
from immich_memories.audio.quiet_part import QUIET_DB, play_quiet_part, step_back
from immich_memories.audio.song_loop import RATE, decode_stereo, write_wav

# 4/4 at 120: bars of 2 s.
_BAR = 2.0
_TWO_QUIETS = (("build", 6), ("quiet", 2), ("build", 6), ("quiet", 4), ("peak", 12))


def _song(quiet_db: float = 0.0, seconds: int = 60) -> np.ndarray:
    """A steady tone, ``quiet_db`` lower from 20 to 32 s."""
    time = np.arange(seconds * RATE) / RATE
    tone = 0.2 * np.sin(2 * np.pi * 220 * time)
    tone[20 * RATE : 32 * RATE] *= 10 ** (-quiet_db / 20)
    return np.stack([tone, tone], axis=1).astype(np.float32)


def _level(audio: np.ndarray, start: float, end: float) -> float:
    part = audio[round(start * RATE) : round(end * RATE)]
    return float(10 * np.log10(np.mean(part.astype(float) ** 2)))


@pytest.mark.parametrize("flash", [0.0, 2.0, -1.0], ids=["plays on", "plays softer", "louder"])
def test_the_quiet_part_is_lowered_by_what_flash_did_not_do_itself(flash):
    lowered, drop = step_back(_song(flash), 20.0, 32.0, _BAR)

    assert drop == pytest.approx(min(QUIET_DB - flash, QUIET_DB), abs=0.05)
    middle = _level(lowered, 24, 28) - _level(lowered, 10, 18)
    assert middle == pytest.approx(-flash - drop, abs=0.1)


def test_a_song_that_already_steps_back_that_far_is_left_alone():
    song = _song(6.0)

    lowered, drop = step_back(song, 20.0, 32.0, _BAR)

    assert drop == 0 and lowered is song


def test_it_goes_down_and_comes_back_over_a_bar_and_touches_nothing_else():
    song = _song()

    lowered, _ = step_back(song, 20.0, 32.0, _BAR)

    levels = [_level(lowered, at, at + 0.25) for at in np.arange(19, 33, 0.25)]
    assert max(abs(np.diff(levels))) < 0.8
    assert np.array_equal(lowered[: 20 * RATE], song[: 20 * RATE])
    assert np.array_equal(lowered[32 * RATE :], song[32 * RATE :])


def _made(
    folder: Path,
    *,
    chorus: float | None,
    verse: float | None = None,
    plan=(("build", 10), ("quiet", 6), ("peak", 14)),
):
    audio, score = folder / "mastered.wav", folder / "flash_v0.abc"
    write_wav(_song(), audio)
    score.write_text("X:1\nM:4/4\nL:1/16\nQ:1/4=120\nK:C\n% verse\n" + "C16|" * 30 + "\n")
    (folder / "flash_v0.shape.json").write_text(json.dumps({"plan": plan, "reason": ""}))
    section = {"name": "chorus", "start": chorus or 32.0, "end": 60.0, "confirmed": bool(chorus)}
    sections = [section]
    if verse is not None:
        sections.insert(0, {"name": "verse", "start": verse, "end": chorus, "confirmed": True})
    body = {"audio": audio.name, "map": {"sections": sections}}
    (folder / "song_map_v0.json").write_text(json.dumps(body))
    return audio, score


@pytest.mark.parametrize("chorus", [32.0, 28.0], ids=["as planned", "two bars early"])
def test_the_drop_ends_where_the_chorus_is_heard(tmp_path, chorus):
    audio, score = _made(tmp_path, chorus=chorus)

    play_quiet_part(audio, score)

    note = json.loads((tmp_path / "flash_v0.shape.json").read_text())["quiet_parts"][0]
    assert (note["start"], note["end"]) == (chorus - 12, chorus)
    played = decode_stereo(audio)
    assert _level(played, chorus - 8, chorus - 4) < _level(played, 4, 12) - 3
    assert _level(played, chorus, chorus + 2) == pytest.approx(_level(played, 4, 12), abs=0.1)


def test_the_song_steps_back_before_both_the_verse_and_the_chorus(tmp_path):
    audio, score = _made(tmp_path, plan=_TWO_QUIETS, verse=16.0, chorus=36.0)
    original = decode_stereo(audio)

    play_quiet_part(audio, score)

    played = decode_stereo(audio)
    rest = _level(original, 4, 12)
    # The first two bars are all ramp, so listen at their join.
    assert _level(played, 13.75, 14.25) < rest - 3
    assert _level(played, 30, 34) < rest - 3
    assert np.array_equal(played[16 * RATE : 28 * RATE], original[16 * RATE : 28 * RATE])


def test_a_missing_verse_leaves_the_drop_before_the_chorus(tmp_path):
    audio, score = _made(tmp_path, plan=_TWO_QUIETS, chorus=36.0)
    original = decode_stereo(audio)

    play_quiet_part(audio, score)

    played = decode_stereo(audio)
    assert np.array_equal(played[: 28 * RATE], original[: 28 * RATE])
    assert _level(played, 30, 34) < _level(original, 4, 12) - 3


def test_the_map_keeps_both_quiet_stretches(tmp_path):
    audio, score = _made(tmp_path, plan=_TWO_QUIETS, verse=16.0, chorus=36.0)

    play_quiet_part(audio, score)

    assert song_map.quiet_stretches(audio) == ((12.0, 16.0), (28.0, 36.0))


def test_the_map_keeps_a_stretch_flash_already_played_quietly(tmp_path):
    audio, score = _made(tmp_path, chorus=32.0)
    write_wav(_song(6.0), audio)
    before = audio.read_bytes()

    play_quiet_part(audio, score)

    assert audio.read_bytes() == before
    assert song_map.quiet_stretches(audio) == ((20.0, 32.0),)
    assert json.loads(score.with_suffix(".shape.json").read_text())["quiet_parts"] == [
        {"start": 20.0, "end": 32.0, "lowered_db": 0.0}
    ]


def test_an_unchanged_quiet_stretch_leaves_the_map_as_it_is(tmp_path):
    audio = tmp_path / "mastered.wav"
    record = tmp_path / "song_map_v0.json"
    before = json.dumps({"audio": audio.name, "quiet": [[12.0, 16.0]]})
    record.write_text(before)

    song_map.note_quiet(audio, [(12.0, 16.0)])

    assert record.read_text() == before


def test_a_missing_or_broken_map_keeps_no_quiet_stretches(tmp_path):
    audio = tmp_path / "mastered.wav"
    song_map.note_quiet(audio, [(12.0, 16.0)])
    assert song_map.quiet_stretches(audio) == ()

    record = tmp_path / "song_map_v0.json"
    record.write_text("{")
    song_map.note_quiet(audio, [(12.0, 16.0)])
    assert record.read_text() == "{"
    assert song_map.quiet_stretches(audio) == ()

    record.write_text(json.dumps({"audio": audio.name, "quiet": [[12.0]]}))
    assert song_map.quiet_stretches(audio) == ()


@pytest.mark.parametrize(
    "made",
    [{"chorus": None}, {"chorus": 32.0, "plan": (("build", 16), ("peak", 14))}],
    ids=["chorus not found for sure", "no calm before the moment"],
)
def test_without_a_sure_chorus_or_a_calm_the_song_plays_as_it_is(tmp_path, made):
    audio, score = _made(tmp_path, **made)
    before = audio.read_bytes()

    play_quiet_part(audio, score)

    assert audio.read_bytes() == before


def test_a_record_that_cannot_be_read_costs_nothing(tmp_path, caplog):
    audio, score = _made(tmp_path, chorus=32.0)
    (tmp_path / "flash_v0.shape.json").write_text("{")
    before = audio.read_bytes()

    play_quiet_part(audio, score)

    assert audio.read_bytes() == before
    assert "plays as it is" in caplog.text
