"""Every downloaded song with a beat keeps it when a longer film loops it (#3456).

The packaged songs have the same check in audio_mixing/. This one runs here because the gate
is where CI has the music library `models fetch` installs.
"""

from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pytest

from immich_memories.audio.beat_grid import music_beats
from immich_memories.audio.mixer import get_audio_duration
from immich_memories.audio.song_loop import loop_track
from immich_memories.music_library import installed_music_v5

pytestmark = pytest.mark.integration


def _faults_of(song: Path) -> tuple[bool, list[str]]:
    """Whether a song has a beat of its own, and what goes wrong with it in a film twice as long.

    A film of any length in between plays the same loop and stops earlier.
    """
    own, _period = music_beats(song)
    if not own:
        return False, []
    film = 2 * get_audio_duration(song)
    with TemporaryDirectory() as folder:
        looped = loop_track(song, film, Path(folder) / "looped.wav")
        heard = np.array(music_beats(looped.path)[0])
    beats = np.array(looped.beats)
    if beats.size < 2:
        return True, ["no beat left"]
    faults = []
    if beats[-1] < film - 2:
        faults.append(f"last beat {film - beats[-1]:.1f} s before the end")
    widest = max(np.diff(own).max(), 1.1 * looped.period)
    if np.diff(beats).max() > widest + 0.02:
        faults.append(f"a gap of {np.diff(beats).max():.2f} s, in the song itself {widest:.2f} s")
    # Listening again can miss a passage, so the middle distance counts and not the worst, and
    # it places a loose beat a little differently: less than a film frame.
    if heard.size:
        off = float(np.median([np.abs(heard - beat).min() for beat in beats]))
        if off > 1 / 30:
            faults.append(f"{1000 * off:.0f} ms beside the music")
    return True, faults


def test_every_song_with_a_beat_has_one_to_the_films_end(gate_version: str) -> None:
    if gate_version != "v2" or not os.environ["IMMICH_GATE_DATABASE_URL"].startswith("sqlite"):
        pytest.skip("the songs are the same for every Immich and store: one leg checks them")
    library = installed_music_v5()
    assert library is not None, "`models fetch` installed no music library"
    songs = sorted(library.rglob("*.opus"))

    with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        checked = dict(zip(songs, pool.map(_faults_of, songs), strict=True))

    assert sum(has_beat for has_beat, _ in checked.values()) >= len(songs) / 2
    assert {song.stem: faults for song, (_, faults) in checked.items() if faults} == {}
