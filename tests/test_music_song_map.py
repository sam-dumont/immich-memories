"""The film's music comes with a record of where its bars and sections fall."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from immich_memories.audio.audio_decode import decode_mono_float
from immich_memories.audio.generators.base import (
    GenerationRequest,
    GenerationResult,
    MusicGenerator,
)
from immich_memories.audio.music_pipeline import MusicPipeline
from tests.test_music_one_piece import _photo_film
from tests.test_song_map import FRAME, melody, play, write_score


class ScoredGenerator(MusicGenerator):
    """Stands in for Flash: the take plays its score's tune, and the score sits beside it."""

    name = "Flash"  # noqa: V107

    def __init__(self, *, scored: bool = True, plays: float | None = None) -> None:
        self.scored = scored
        self.plays = plays

    async def is_available(self) -> bool:
        return True

    @property
    def max_take_seconds(self) -> int:
        return 600

    async def generate(self, request: GenerationRequest, progress_callback=None):
        request.output_dir.mkdir(parents=True, exist_ok=True)
        path = request.output_dir / f"flash_v{request.variation_index}.wav"
        seconds = self.plays or request.duration_seconds
        tune = melody(round(seconds / 2))
        play(path, tune, seconds=seconds)
        score = write_score(path.with_suffix(".abc"), tune, sections=(("intro", len(tune)),))
        return GenerationResult(
            audio_path=path,
            duration_seconds=request.duration_seconds,
            prompt="calm",
            backend_name=self.name,
            metadata={"score_path": score if self.scored else None, "bpm": 120},
        )


def _attack_near(audio: np.ndarray, seconds: float) -> float:
    """Where the hit nearest ``seconds`` starts in the audio."""
    start = max(int((seconds - 0.1) * 48000), 0)
    loud = np.abs(audio[start : start + 9600])
    return (start + int(np.argmax(loud > 0.3 * loud.max()))) / 48000


async def _make(generator: MusicGenerator, out: Path, *, film: float) -> dict:
    async with MusicPipeline(generators=[generator]) as pipeline:
        await pipeline.generate_music_for_video(
            timeline=_photo_film(8, film_seconds=film), output_dir=out, num_versions=1
        )
    return json.loads((out / "song_map_v0.json").read_text())


async def test_the_map_is_of_the_music_the_film_plays(tmp_path: Path) -> None:
    saved = await _make(ScoredGenerator(), tmp_path, film=30.0)

    assert saved["audio"] == "mastered_version_0.wav"
    assert saved["evidence"]["source"] == "score", saved["evidence"]
    # Measured in the file the film plays: mastering delays it by about a frame.
    mastered = decode_mono_float(tmp_path / saved["audio"], 48000)
    assert mastered is not None
    errors = [
        abs(_attack_near(mastered, bar["downbeat"]) - bar["downbeat"])
        for bar in saved["map"]["bars"][1:]
    ]
    assert len(errors) >= 13 and max(errors) <= FRAME
    assert saved["map"]["bars"][-1]["downbeat"] < 31.0
    assert saved["map"]["sections"][-1]["end"] <= 31.1


async def test_a_song_looped_to_the_films_length_keeps_no_sections(tmp_path: Path) -> None:
    saved = await _make(ScoredGenerator(plays=40), tmp_path, film=70.0)

    assert saved["map"]["source"] == "measured" and saved["map"]["sections"] == []
    assert saved["evidence"]["reason"] == "the song loops: its score covers only the first pass"


async def test_a_take_with_no_score_is_mapped_from_its_beats(tmp_path: Path) -> None:
    saved = await _make(ScoredGenerator(scored=False), tmp_path, film=30.0)

    assert saved["map"]["source"] == "measured"
    assert saved["evidence"]["reason"] == "no score"
