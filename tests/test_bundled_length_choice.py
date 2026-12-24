"""A short film plays a short bundled song, a longer film a long one.

A song lasts until its outro (`song_loop.plays_for`). The film moves to the long songs where
no short one lasts until its end, so neither has to loop before it must.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from immich_memories.audio.bundled_music import bundled_track_for_mood
from immich_memories.audio.style_gate import StyleGate

LENGTHS = {"short_a": 84.0, "short_b": 88.0, "long_a": 236.0, "long_b": 239.0}


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "library" / "energetic"
    folder.mkdir(parents=True)
    for name in LENGTHS:
        (folder / f"{name}.opus").write_bytes(b"")
    # WHY: replaces the FFmpeg decodes; the tracks are empty files with a known length.
    monkeypatch.setattr("immich_memories.audio.song_loop.plays_for", lambda p: LENGTHS[p.stem])
    return tmp_path / "library"


def _picks(library: Path, seconds: float | None, **kwargs) -> set[str]:
    picks = (
        bundled_track_for_mood("energetic", library=library, film_seconds=seconds, **kwargs)
        for _ in range(80)
    )
    return {track.stem for track in picks if track}


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (45.0, {"short_a", "short_b"}),
        (84.0, {"short_a", "short_b"}),
        (87.0, {"short_b"}),
        (89.0, {"long_a", "long_b"}),
        (160.0, {"long_a", "long_b"}),
        (300.0, {"long_a", "long_b"}),
    ],
)
def test_the_film_length_picks_the_group(library: Path, seconds: float, expected) -> None:
    assert _picks(library, seconds) == expected


def test_a_film_of_unknown_length_reads_no_lengths(library: Path, monkeypatch) -> None:
    def refuse(_path: Path) -> float:
        raise AssertionError("no length was asked for")

    monkeypatch.setattr("immich_memories.audio.song_loop.plays_for", refuse)

    assert _picks(library, None) == set(LENGTHS)


def test_the_beat_decides_within_the_group(library: Path, monkeypatch) -> None:
    # WHY: replaces the FFmpeg tempo read; 120 BPM lands on a 4 s photo, 100 does not.
    monkeypatch.setattr(
        "immich_memories.audio.track_tempo.detect_bpm",
        lambda p: 120.0 if p.stem in {"short_a", "long_b"} else 100.0,
    )

    assert _picks(library, 45.0, cadence_seconds=4.0) == {"short_a"}
    assert _picks(library, 160.0, cadence_seconds=4.0) == {"long_b"}


@pytest.mark.parametrize(
    ("kept", "seconds"), [("short", 160.0), ("long", 45.0)], ids=["only short", "only long"]
)
def test_a_style_with_one_length_plays_it_rather_than_another_style(
    library: Path, kept: str, seconds: float
) -> None:
    gated = {f"energetic/{name}.opus": "funk" for name in LENGTHS if not name.startswith(kept)}
    (library / "styles.json").write_text(json.dumps(gated))

    assert _picks(library, seconds, gate=StyleGate()) == {n for n in LENGTHS if n.startswith(kept)}


def test_a_track_that_cannot_be_read_is_left_out(library: Path, monkeypatch) -> None:
    def read(path: Path) -> float:
        if path.stem == "long_a":
            raise OSError("unreadable")
        return LENGTHS[path.stem]

    monkeypatch.setattr("immich_memories.audio.song_loop.plays_for", read)

    assert _picks(library, 180.0) == {"long_b"}
