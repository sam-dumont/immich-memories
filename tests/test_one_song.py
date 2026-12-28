"""A film gets one song for its whole length, and its cuts get that song's beats."""

from __future__ import annotations

import logging
import wave
from pathlib import Path

import pytest

from immich_memories.audio.audio_decode import audio_timeout
from immich_memories.audio.beat_grid import music_beats
from immich_memories.audio.generators import flash_api_backend
from immich_memories.audio.generators.ace_step_backend import ACEStepBackend, ACEStepConfig
from immich_memories.audio.generators.base import (
    GenerationRequest,
    GenerationResult,
    MusicGenerator,
)
from immich_memories.audio.generators.flash_api_backend import FlashApiBackend, FlashApiConfig
from immich_memories.audio.generators.flash_backend import FlashBackend
from immich_memories.audio.generators.flash_service import FlashService
from immich_memories.audio.generators.music_take import take_timeout
from immich_memories.audio.music_pipeline import MusicPipeline
from immich_memories.config.loader import Config
from immich_memories.generate_music import MusicSelection, _covering
from immich_memories.generate_music_first import make_film_music
from tests.flash_service_fakes import StubWorker, serving
from tests.test_generate_coverage import TestGenerateMemoryRun as _GenerationHarness
from tests.test_music_one_piece import _photo_film
from tests.test_song_loop import BEAT, _song, _write


class OneSong(MusicGenerator):
    """Flash's contract: any length in one take. Its song plays ``plays`` seconds."""

    def __init__(self, plays: float, cap: int | None = None):
        self._plays, self._cap = plays, cap
        self.requests: list[GenerationRequest] = []

    @property
    def name(self) -> str:
        return "Flash"

    @property
    def max_take_seconds(self) -> int | None:
        return self._cap

    async def is_available(self) -> bool:
        return True

    async def generate(self, request, progress_callback=None) -> GenerationResult:
        self.requests.append(request)
        path = _write(request.output_dir / "song.wav", _song(self._plays + 6, outro_at=self._plays))
        return GenerationResult(audio_path=path, prompt="song", backend_name=self.name)


async def _music(generator: MusicGenerator, seconds: float, folder: Path):
    async with MusicPipeline(generators=[generator]) as pipeline:
        made = await pipeline.generate_music_for_video(
            timeline=_photo_film(30, film_seconds=seconds), output_dir=folder, num_versions=1
        )
    return made.versions[0]


async def test_flash_makes_one_take_past_the_end_of_a_long_film(tmp_path: Path) -> None:
    flash = OneSong(plays=165)

    music = await _music(flash, 150.0, tmp_path)

    assert [request.duration_seconds for request in flash.requests] == [159]
    assert music.cuts_follow


async def test_a_song_that_ends_early_plays_on_and_the_log_says_so(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    flash = OneSong(plays=70)

    with caplog.at_level(logging.WARNING):
        music = await _music(flash, 150.0, tmp_path)

    assert len(flash.requests) == 1
    assert "asked for 159 s and its song ends after" in caplog.text
    beats, period = music_beats(music.full_mix)
    assert period == pytest.approx(BEAT, rel=0.02)
    assert beats[-1] > 148


async def test_an_older_flash_server_is_asked_for_what_it_makes_and_its_song_loops(
    tmp_path: Path,
) -> None:
    flash = OneSong(plays=60, cap=70)

    music = await _music(flash, 150.0, tmp_path)

    assert [request.duration_seconds for request in flash.requests] == [70]
    assert music_beats(music.full_mix)[0][-1] > 148


async def test_ace_step_makes_one_short_song_that_loops_and_the_cuts_do_not_follow_it(
    tmp_path: Path,
) -> None:
    class ACE(OneSong):
        cuts_follow = False

    ace = ACE(plays=80, cap=90)

    music = await _music(ace, 150.0, tmp_path)

    assert [request.duration_seconds for request in ace.requests] == [90]
    assert music_beats(music.full_mix)[0][-1] > 148
    assert not music.cuts_follow


def test_flash_has_no_length_of_its_own_and_ace_step_does() -> None:
    assert FlashBackend().max_take_seconds is None and FlashBackend().cuts_follow
    ace = ACEStepBackend(ACEStepConfig())
    assert ace.max_take_seconds == 90 and not ace.cuts_follow


async def test_a_flash_server_takes_a_fifteen_minute_song(tmp_path: Path) -> None:
    stub = StubWorker()
    service = FlashService(stub, ready=lambda: True, workdir=tmp_path / "svc")
    with serving(service) as url:
        backend = FlashApiBackend(FlashApiConfig(url))
        assert await backend.is_available()
        assert backend.max_take_seconds is None
        song = await backend.generate(
            GenerationRequest(prompt="calm", duration_seconds=900, output_dir=tmp_path / "out")
        )

    assert stub.seen[0].duration == 900
    with wave.open(str(song.audio_path)) as audio:
        assert audio.getnframes() / audio.getframerate() == 900


async def test_an_older_flash_server_is_named_with_its_fix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    service = FlashService(StubWorker(), ready=lambda: True, workdir=tmp_path / "svc")
    # What a service from before 1.2 answers.
    monkeypatch.setattr(service, "health", lambda: {"status": "ok", "busy": False})
    monkeypatch.setattr(flash_api_backend, "_HEALTH_WINDOW_SECONDS", 0.0)
    with serving(service) as url, caplog.at_level(logging.WARNING):
        backend = FlashApiBackend(FlashApiConfig(url))
        assert await backend.is_available()

    assert backend.max_take_seconds == 300
    assert "Update Immich Memories on that server" in caplog.text


def test_a_take_may_run_longer_the_longer_its_song() -> None:
    assert take_timeout(3600, 900) - take_timeout(3600, 60) == 30 * 840


def test_a_library_track_that_fades_before_the_film_ends_is_looped(tmp_path: Path) -> None:
    """80 s long, and quiet from 73 s on: a 76 s film used to end over its outro."""
    track = _write(tmp_path / "track.wav", _song())

    assert _covering(track, 76.0, tmp_path / "run") is not None
    assert _covering(track, 60.0, tmp_path / "run") is None


@pytest.mark.parametrize("follow", [True, False])
def test_a_film_is_cut_on_the_beat_only_when_its_music_is_one_song(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, follow: bool
) -> None:
    params = _GenerationHarness()._make_params(tmp_path, no_music=False)
    track = _write(tmp_path / "song.wav", _song(30, outro_at=30))
    # WHY: laying out the film needs a whole frozen run, and choosing music a library.
    monkeypatch.setattr(
        "immich_memories.generate_music_first.planned_film", lambda *_: ((), 20.0, 30.0, 19.0, None)
    )
    monkeypatch.setattr(
        "immich_memories.generate_music.resolve_music",
        lambda **_: MusicSelection(track, cuts_follow=follow),
    )

    music = make_film_music(params, tmp_path)

    assert music is not None and bool(music.beats) is follow


async def test_ace_step_says_once_a_run_that_it_is_deprecated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ace = ACEStepBackend(ACEStepConfig(mode="api"))

    async def take(*_args) -> str:
        return "song"

    # WHY: the server is the network boundary; the message is what is read here.
    monkeypatch.setattr(ace, "_generate_api", take)
    monkeypatch.setattr(ace, "_get_effective_mode", lambda: "api")
    request = GenerationRequest(prompt="calm", output_dir=tmp_path)
    with caplog.at_level(logging.WARNING):
        await ace.generate(request)
        await ace.generate(request)

    assert caplog.text.count("ACE-Step is deprecated") == 1
    assert "make install-flash" in caplog.text and "flash_api_url" in caplog.text


def test_a_long_mix_gets_longer_than_a_short_one() -> None:
    assert audio_timeout(60) == 900
    assert audio_timeout(3600) > 5 * 3600


def test_a_config_that_still_sets_the_take_lengths_loads_and_is_told(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    file = tmp_path / "config.yaml"
    file.write_text("audio:\n  music_block_seconds: 60\n  max_music_blocks: 2\n")

    with caplog.at_level(logging.WARNING):
        Config.from_yaml(file)

    assert "audio.music_block_seconds: a film gets one song" in caplog.text
    assert "audio.max_music_blocks" in caplog.text
