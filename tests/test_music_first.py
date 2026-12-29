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
        "immich_memories.generate_music_first.planned_film", lambda *_: ((), 20.0, 30.0)
    )

    music = make_film_music(params, tmp_path)

    assert music is not None
    assert music.selection.path == track
    assert music.period == pytest.approx(0.5, abs=0.01)
    assert music.beats[0] == pytest.approx(0.25, abs=1 / 30)


def _music_for_a_film_of(seconds: float, track: Path, tmp_path: Path, monkeypatch) -> FilmMusic:
    params = _GenerationHarness()._make_params(tmp_path, no_music=False)
    params.music_path = track
    # WHY: laying out the film needs a whole frozen run; the track is what is read here.
    monkeypatch.setattr(
        "immich_memories.generate_music_first.planned_film",
        lambda *_: ((), seconds, 30.0),
    )
    music = make_film_music(params, tmp_path)
    assert music is not None
    return music


def test_a_chosen_song_shorter_than_the_film_keeps_its_beat_to_the_end(tmp_path, monkeypatch):
    # A length that is no whole number of beats: played again from its start, it falls out of step.
    track = _click_track(tmp_path / "clicks.wav", seconds=30.3)
    before = track.read_bytes()

    music = _music_for_a_film_of(70.0, track, tmp_path, monkeypatch)

    second_half = [beat for beat in music.beats if 35 < beat < 70]
    assert len(second_half) >= 65
    steps = (np.array(second_half) - 0.25) / 0.5
    assert np.abs(steps - np.round(steps)).max() * 0.5 < 1 / 30
    assert track.read_bytes() == before


def test_a_chosen_song_that_lasts_the_film_stays_as_it_is(tmp_path, monkeypatch):
    """Also when it ends quietly: a song from the library would leave before that."""
    track = _click_track(tmp_path / "clicks.wav", seconds=30.0)
    quiet_end = tmp_path / "quiet-end.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(track), "-af",
         "volume=0.1:enable='gt(t,15)'", str(quiet_end)],
        check=True,
    )  # fmt: skip

    music = _music_for_a_film_of(25.0, quiet_end, tmp_path, monkeypatch)

    assert music.selection.path == quiet_end


def test_a_film_that_cannot_be_laid_out_gets_its_music_after_the_render(tmp_path, monkeypatch):
    helper = _GenerationHarness()
    params = helper._make_params(tmp_path, no_music=False)

    def unreadable(*_args):
        raise KeyError("timing")

    # WHY: a layout that fails is the case under test.
    monkeypatch.setattr("immich_memories.generate_music_first.planned_film", unreadable)
    assert make_film_music(params, tmp_path) is None
