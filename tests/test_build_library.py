"""Build a library from synthetic songs, then read the maps as a film would."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from immich_memories.audio.bundled_music import track_map
from tests.test_song_map import FRAME, melody, play, write_score


def _build(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    script = Path(__file__).parents[1] / "scripts/build_library.py"
    return subprocess.run(
        [sys.executable, str(script), str(root), *args], capture_output=True, text=True
    )


@pytest.fixture
def library(tmp_path: Path) -> Path:
    root = tmp_path / "library"
    for seed, mood in enumerate(("happy", "calm"), start=1):
        track = root / mood / "tune.wav"
        track.parent.mkdir(parents=True)
        tune = melody(12, seed=seed)
        play(track, tune)
        write_score(track.with_suffix(".abc"), tune)
    return root


def test_each_mood_keeps_its_bars_and_sections(library: Path) -> None:
    result = _build(library)

    assert result.returncode == 0, result.stderr
    tracks = json.loads((library / "maps.json").read_text())["tracks"]
    assert set(tracks) == {"happy/tune.wav", "calm/tune.wav"}
    for song in tracks.values():
        assert [bar["downbeat"] for bar in song["bars"]] == pytest.approx(
            range(0, 24, 2), abs=FRAME
        )
        assert [section["name"] for section in song["sections"]] == ["intro", "verse"]


def test_a_missing_score_fails_the_build_unless_partial(library: Path) -> None:
    (library / "happy/tune.abc").unlink()

    refused = _build(library)
    assert refused.returncode == 1, refused.stderr
    assert "happy/tune.wav: no score" in refused.stdout

    partial = _build(library, "--partial")
    assert partial.returncode == 0, partial.stderr
    assert "happy/tune.wav: no score" in partial.stdout
    assert list(json.loads((library / "maps.json").read_text())["tracks"]) == ["calm/tune.wav"]


def test_refusals_report_the_score_mismatch_or_the_downbeat_share(library: Path) -> None:
    write_score(library / "happy/tune.abc", melody(12), bpm=97)
    play(library / "calm/tune.wav", melody(12, seed=2), heavy=2)

    result = _build(library, "--partial")

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "calm/tune.wav: downbeats_heard_share=0.0",
        "happy/tune.wav: the score's tempo is not the song's",
    ]
    assert json.loads((library / "maps.json").read_text())["tracks"] == {}


def test_the_archive_repeats_byte_for_byte_without_the_scores(
    library: Path, tmp_path: Path
) -> None:
    (library / "styles.json").write_text("{}")
    (library / "LICENSE-MUSIC").write_text("Test licence")
    first, second = tmp_path / "first.tar", tmp_path / "second.tar"

    for path in (first, second):
        result = _build(library, "--tar", str(path))
        assert result.returncode == 0, result.stderr
        assert hashlib.sha256(path.read_bytes()).hexdigest() in result.stdout

    assert first.read_bytes() == second.read_bytes()
    with tarfile.open(first) as bundle:
        assert bundle.getnames() == [
            "music-v6/LICENSE-MUSIC",
            "music-v6/calm/tune.wav",
            "music-v6/happy/tune.wav",
            "music-v6/maps.json",
            "music-v6/styles.json",
        ]
        for member in bundle:
            assert member.mtime == member.uid == member.gid == 0
            source = library / member.name.removeprefix("music-v6/")
            assert member.size == source.stat().st_size
            assert bundle.extractfile(member).read() == source.read_bytes()


def test_a_film_can_read_the_built_map(library: Path) -> None:
    result = _build(library)

    assert result.returncode == 0, result.stderr
    song = track_map(library / "calm/tune.wav", library)
    assert song is not None
    assert song["bars"][4]["downbeat"] == pytest.approx(8, abs=FRAME)
    assert song["sections"][1]["name"] == "verse"
