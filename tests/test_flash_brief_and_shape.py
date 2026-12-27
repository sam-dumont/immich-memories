"""A film with a genre of its own and a biggest moment: one Flash song follows both."""

from __future__ import annotations

import json
from pathlib import Path

from immich_memories.audio.abc_score import parse_score
from immich_memories.audio.generators import flash_environment
from immich_memories.audio.generators.ace_step_model_choice import HostMemory, flash_plan
from immich_memories.audio.generators.flash_backend import FlashBackend
from immich_memories.audio.genre_roster import GENRES
from immich_memories.config.loader import Config
from immich_memories.generate_music import resolve_music
from immich_memories.processing.assembly_config import AssemblyClip
from tests.test_score_shape import _score
from tests.test_song_map import melody, play

# One letter a shot of 4 s: "b" is on screen far longer than any other story.
_STORIES = "aaaaaccccc" + "bbbbbbbbbb" + "ddddd"


class _Worker:
    """Stands in for the Flash worker: writes its score, then plays the one it is given."""

    def __init__(self) -> None:
        self.asked: list[dict] = []

    def __call__(self, _python: Path, payload: dict, _timeout: float) -> dict:
        self.asked.append(payload)
        play(Path(payload["output"]), melody(8), seconds=payload["duration"])
        return {
            "audio_path": payload["output"],
            "seconds": payload["duration"],
            "bpm": 120,
            "planned_bpm": 120.0,
            "planned_caption": "",
            "abc": payload.get("score", _score()),
        }


def _film(attempt: Path) -> list[AssemblyClip]:
    carriers = [
        {"asset_id": f"a{i}", "story_episode": story, "taken": f"2031-07-0{1 + i // 5}T12:00:00"}
        for i, story in enumerate(_STORIES)
    ]
    (attempt / "plan.private.json").write_text(json.dumps({"carriers": carriers}))
    return [
        AssemblyClip(Path(), 4.0, date="2031-07-01", asset_id=f"a{i}", is_photo=True)
        for i in range(len(_STORIES))
    ]


def _song_of(tmp_path: Path, monkeypatch) -> tuple[dict, list[dict]]:
    """The brief the run recorded, and what Flash was asked for, for one film."""
    worker = _Worker()
    flash = FlashBackend(plan=flash_plan(HostMemory(unified_gib=128.0, chip="Apple M5 Max")))
    # WHY: the worker process loads 10 GB of weights and runs the model.
    monkeypatch.setattr("immich_memories.audio.generators.flash_backend.run_worker", worker)
    monkeypatch.setattr(flash_environment, "flash_python", lambda: tmp_path / "python")
    monkeypatch.setattr(FlashBackend, "is_available", _installed)
    monkeypatch.setattr(
        "immich_memories.audio.music_pipeline._ace_step_generators", lambda _: ([flash], "")
    )
    # WHY: no configured music generator may reach a real one.
    monkeypatch.setattr("immich_memories.generate_music.ace_step_bundled_reason", lambda _: None)
    monkeypatch.setattr("immich_memories.audio.music_pipeline._stem_separator", lambda *_: None)
    config = Config(tier="basic")
    config.ace_step.enabled = True
    config.cache.directory = str(tmp_path / "cache")

    selection = resolve_music(
        config,
        None,
        False,
        _film(tmp_path),
        tmp_path / "run",
        "trip",
        transition_overlap=0.5,
        editorial_attempt_dir=tmp_path,
        video_duration=94.0,
    )

    assert selection.path is not None
    return json.loads((tmp_path / "music-brief.private.json").read_text()), worker.asked


async def _installed(_self) -> bool:
    return True


def test_the_drawn_genre_and_the_shaped_score_are_asked_for_in_one_song(tmp_path, monkeypatch):
    brief, (score_pass, song) = _song_of(tmp_path, monkeypatch)

    genre = GENRES[brief["genre"]]
    assert score_pass["score_only"] is True
    assert score_pass["bpm_band"] == list(genre.tempo)
    # The song keeps the tempo its score is written in, 120, inside the genre's or not.
    assert song["bpm"] == 120
    assert song["bpm_band"] == [min(120, genre.tempo[0]), max(120, genre.tempo[1])]
    assert score_pass["caption"] == song["caption"]
    assert brief["style"] in song["caption"] and brief["instruments"] in song["caption"]
    assert score_pass["seed"] == song["seed"]
    # The song is Flash's own passages, laid out again around the film's moment.
    assert song["score"] != _score()
    assert len(parse_score(song["score"]).metres) > len(parse_score(_score()).metres)
