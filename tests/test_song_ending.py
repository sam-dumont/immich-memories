"""A song loops only when it ends before the film does, never to fill the room past it."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.generators.base import GenerationRequest, GenerationResult
from immich_memories.audio.music_pipeline import _to_film_length
from immich_memories.audio.song_loop import RATE, decode_stereo, write_wav

_FILM, _FILM_AND_ROOM = 40.0, 48.0  # the planned film, and with room for a longer one


def _made(folder: Path, seconds: float, ending_from: float | None) -> GenerationResult:
    """A tone of ``seconds`` with a click on every beat, as a backend hands it over."""
    at = np.arange(round(seconds * RATE)) / RATE
    tone = 0.2 * np.sin(2 * np.pi * 220 * at) + 0.5 * (at % 0.5 < 0.02)
    song = folder / "flash_v0.wav"
    write_wav(np.stack([tone, tone], axis=1).astype(np.float32), song)
    return GenerationResult(
        audio_path=song,
        duration_seconds=seconds,
        prompt="",
        backend_name="Flash",
        metadata={"ending_from": ending_from},
    )


@pytest.mark.parametrize(
    ("seconds", "ending_from", "loops"),
    [
        (41.0, None, False),  # it outlasts the film, though not the room past it
        (38.0, None, True),
        (38.0, 37.0, False),  # shaped: the rest of the film is its own outro
        (25.0, 37.0, True),  # shaped, but it stopped long before its outro
    ],
)
def test_a_song_that_plays_to_the_end_of_the_film_is_left_to_end(
    tmp_path, seconds, ending_from, loops
):
    take = GenerationRequest(prompt="", duration_seconds=56, output_dir=tmp_path)

    kept = _to_film_length(_made(tmp_path, seconds, ending_from), take, _FILM_AND_ROOM, _FILM)

    audio = decode_stereo(kept.audio_path)
    assert audio.shape[0] == pytest.approx(_FILM_AND_ROOM * RATE, abs=RATE // 10)
    after_the_song = audio[round(42 * RATE) : round(46 * RATE)]
    assert bool(np.abs(after_the_song).max() > 0.01) is loops
    assert kept.metadata.get("looped", False) is loops
