"""A film's music is made before it is drawn, and its beats reach the render (#2473)."""

from __future__ import annotations

import subprocess
from contextlib import ExitStack
from pathlib import Path

import numpy as np
import pytest

from immich_memories.generate import GenerationError, generate_memory
from immich_memories.generate_music import MusicSelection
from immich_memories.generate_music_first import FilmMusic, make_film_music
from tests.test_generate_coverage import TestGenerateMemoryRun as _GenerationHarness


def _run(tmp_path: Path, monkeypatch, music: FilmMusic | None, *, deferred: bool = False):
    helper = _GenerationHarness()
    params = helper._make_params(tmp_path, no_music=False)
    patches, _, _ = helper._patch_inner_deps(tmp_path)
    events: list[str] = []
    rendered: list = []

    def make(*_args, **_kwargs):
        events.append("music")
        return music

    def render(params, *_args, **_kwargs):
        events.append("render")
        rendered.append(params)
        raise GenerationError("stop at render")

    async def release(**_kwargs):
        return None

    # WHY: model release, music and the render are the run's device and media boundaries;
    # this checks only their order and what reaches the render.
    monkeypatch.setattr("immich_memories.local_inference.local_models.release", release)
    # WHY: see above; the music is a recorded stand-in.
    monkeypatch.setattr("immich_memories.generate.make_film_music", make)
    # WHY: see above; the render stops the run once it has seen its params.
    monkeypatch.setattr("immich_memories.generate_render.render_base", render)
    with ExitStack() as stack:
        mocks = {name: stack.enter_context(p) for name, p in patches.items()}
        with pytest.raises(GenerationError, match="stop at render"):
            generate_memory(
                params, run_tracker=mocks["tracker"].return_value, defer_finalization=deferred
            )
    return events, rendered[0]


def test_the_music_is_made_before_the_film_is_drawn_and_its_beats_reach_the_render(
    tmp_path, monkeypatch
):
    music = FilmMusic(MusicSelection(tmp_path / "track.wav"), beats=(0.5, 1.0, 1.5), period=0.5)
    events, rendered = _run(tmp_path, monkeypatch, music)
    assert events == ["music", "render"]
    assert rendered.beat_times == (0.5, 1.0, 1.5)
    assert rendered.beat_period == 0.5


def test_music_without_a_beat_leaves_the_cuts_where_they_are(tmp_path, monkeypatch):
    events, rendered = _run(tmp_path, monkeypatch, FilmMusic(MusicSelection(None)))
    assert events == ["music", "render"]
    assert rendered.beat_times == ()


def test_a_worker_never_makes_music_it_only_draws_the_film(tmp_path, monkeypatch):
    events, rendered = _run(tmp_path, monkeypatch, None, deferred=True)
    assert events == ["render"]


def _click_track(path: Path, bpm: float = 120.0, seconds: float = 30.0) -> Path:
    rate = 48_000
    rng = np.random.default_rng(1)
    mono = 0.02 * rng.standard_normal(int(seconds * rate)).astype(np.float32)
    for beat in np.arange(0.25, seconds, 60.0 / bpm):
        start = int(beat * rate)
        mono[start : start + 480] += (np.hanning(480) * np.sign(rng.standard_normal(480))).astype(
            np.float32
        )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "-",
         "-c:a", "pcm_s16le", str(path)],
        input=mono.tobytes(), check=True,
    )  # fmt: skip
    return path


def test_a_chosen_track_is_read_for_its_beats(tmp_path, monkeypatch):
    helper = _GenerationHarness()
    track = _click_track(tmp_path / "clicks.wav")
    params = helper._make_params(tmp_path, no_music=False)
    params.music_path = track
    # WHY: laying out the film needs a whole frozen run; the track is what is read here.
    monkeypatch.setattr(
        "immich_memories.generate_music_first.planned_film", lambda *_: ((), 20.0, 30.0, 19.0)
    )

    music = make_film_music(params, tmp_path)

    assert music is not None
    assert music.selection.path == track
    assert music.period == pytest.approx(0.5, abs=0.01)
    assert music.beats[0] == pytest.approx(0.25, abs=1 / 30)


def test_a_film_that_cannot_be_laid_out_gets_its_music_after_the_render(tmp_path, monkeypatch):
    helper = _GenerationHarness()
    params = helper._make_params(tmp_path, no_music=False)

    def unreadable(*_args):
        raise KeyError("timing")

    # WHY: a layout that fails is the case under test.
    monkeypatch.setattr("immich_memories.generate_music_first.planned_film", unreadable)
    assert make_film_music(params, tmp_path) is None


def test_the_song_is_shaped_to_the_films_own_length_not_the_room_left_for_its_beat(
    tmp_path, monkeypatch
):
    params = _GenerationHarness()._make_params(tmp_path, no_music=False)
    asked: dict[str, float] = {}

    def resolve(**kwargs):
        asked.update(kwargs)
        return MusicSelection(None)

    # WHY: laying out the film needs a whole frozen run; the lengths handed on are under test.
    monkeypatch.setattr(
        "immich_memories.generate_music_first.planned_film", lambda *_: ((), 61.8, 30.0, 60.0)
    )
    monkeypatch.setattr("immich_memories.generate_music.resolve_music", resolve)

    make_film_music(params, tmp_path)

    assert (asked["video_duration"], asked["planned_seconds"]) == (pytest.approx(63.8), 60.0)
