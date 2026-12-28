"""Every packaged song with a beat keeps it when a longer film loops it (#3456)."""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.beat_grid import music_beats
from immich_memories.generate_music_first import make_film_music
from immich_memories.music_library import MUSIC_V5_MOODS
from tests.integration.conftest import requires_ffmpeg
from tests.test_generate_coverage import TestGenerateMemoryRun as _GenerationHarness

pytestmark = [pytest.mark.integration, requires_ffmpeg]

SONGS = sorted(
    (Path(__file__).parents[3] / "packages/immich-memories-music").rglob("tracks/*/*.opus")
)
FILM_SECONDS = 92.0


def test_the_packaged_songs_are_here() -> None:
    assert len(SONGS) == 28


@pytest.mark.parametrize("song", SONGS, ids=lambda song: song.stem)
def test_a_song_with_a_beat_has_one_to_the_films_end(song: Path, tmp_path, monkeypatch) -> None:
    own, _period = music_beats(song)
    if not own:
        pytest.skip("no clear beat of its own")
    params = _GenerationHarness()._make_params(tmp_path, no_music=False)
    # A library with this one song for every mood, so the film can't pick another.
    for mood in MUSIC_V5_MOODS:
        (tmp_path / "library" / mood).mkdir(parents=True)
        shutil.copy(song, tmp_path / "library" / mood)
    params.config.audio.local_music_dir = str(tmp_path / "library")
    params.config.ace_step.enabled = params.config.musicgen.enabled = False
    # WHY: laying out the film needs a whole frozen run; the song is what is read here.
    monkeypatch.setattr(
        "immich_memories.generate_music_first.planned_film",
        lambda *_: ((), FILM_SECONDS, 30.0, FILM_SECONDS, None),
    )

    music = make_film_music(params, tmp_path)

    assert music is not None and music.beats
    assert song.stem in music.selection.path.name
    assert music.beats[-1] > FILM_SECONDS - 2
    # Even over the seams, but for a passage where the song itself plays no clear beat.
    widest = max(np.diff(own).max(), 1.1 * music.period)
    assert np.diff(music.beats).max() <= widest + 0.02
    # And where the finished song plays them: polishing it may not move the sound.
    heard = np.array(music_beats(music.selection.path)[0])
    if heard.size:
        assert np.median([np.abs(heard - beat).min() for beat in music.beats]) < 0.02
