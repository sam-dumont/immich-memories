"""The Flash API backend against a real Flash service: waiting, failing and falling back."""

from __future__ import annotations

import asyncio
import socket
import threading
import wave

import httpx
import pytest

from immich_memories.audio.generators import flash_api_backend, music_take
from immich_memories.audio.generators.base import (
    GenerationFailure,
    GenerationRequest,
    GenerationTimeout,
)
from immich_memories.audio.generators.flash_api_backend import FlashApiBackend, FlashApiConfig
from immich_memories.audio.generators.flash_service import FlashService, parse_take
from immich_memories.audio.score_shape import FilmShape
from tests.flash_service_fakes import StubWorker, serving
from tests.test_score_shape import _score

TOKEN = "s3cret-token"  # noqa: S105


@pytest.fixture(autouse=True)
def quick_polls(monkeypatch):
    # WHY: the real poll and busy waits are seconds; the timing is not what these test.
    monkeypatch.setattr(flash_api_backend, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(flash_api_backend, "_MAX_BUSY_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(flash_api_backend, "_HEALTH_WINDOW_SECONDS", 0.0)
    monkeypatch.setattr(flash_api_backend, "_SUBMIT_WINDOW_SECONDS", 0.0)
    monkeypatch.setattr(music_take, "_WORK_PER_SECOND", 0)


def _request(tmp_path, **kwargs) -> GenerationRequest:
    return GenerationRequest(
        prompt="calm", duration_seconds=30, output_dir=tmp_path / "out", seed=7, **kwargs
    )


def _service(stub, tmp_path, **kwargs) -> FlashService:
    return FlashService(stub, ready=lambda: True, workdir=tmp_path / "svc", **kwargs)


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def test_a_take_is_asked_with_the_films_fields_and_comes_back_as_a_wav(tmp_path):
    stub = StubWorker()
    with serving(_service(stub, tmp_path, token=TOKEN)) as url:
        backend = FlashApiBackend(FlashApiConfig(url, TOKEN, timeout_seconds=30))

        assert await backend.is_available()
        result = await backend.generate(_request(tmp_path))

    with wave.open(str(result.audio_path)) as wav:
        assert wav.getnframes() / wav.getframerate() == 30
    assert result.audio_path.name == "flash_v0.wav"
    assert result.backend_name == "ACE Music V1 Flash (server)"
    assert result.metadata["mode"] == "api" and result.metadata["bpm"] == 80
    asked = stub.seen[0]
    assert asked.caption == result.prompt
    assert asked.seed == 7
    assert asked.bpm_band == (50, 100)
    assert asked.timesignature == "4"


async def test_the_score_the_server_was_given_is_kept_beside_the_take(tmp_path):
    stub = StubWorker()
    stub.abc = "X:1\nK:C\nz32|\n"
    with serving(_service(stub, tmp_path)) as url:
        result = await FlashApiBackend(FlashApiConfig(url)).generate(_request(tmp_path))

    assert result.metadata["score_path"] == result.audio_path.with_suffix(".abc")
    assert result.metadata["score_path"].read_text() == stub.abc


async def test_a_take_without_a_score_says_so(tmp_path):
    with serving(_service(StubWorker(), tmp_path)) as url:
        result = await FlashApiBackend(FlashApiConfig(url)).generate(_request(tmp_path))

    assert result.metadata["score_path"] is None
    assert not result.audio_path.with_suffix(".abc").exists()


async def test_the_servers_copy_is_deleted_once_the_film_has_the_audio(tmp_path):
    stub = StubWorker()
    service = _service(stub, tmp_path)
    with serving(service) as url:
        result = await FlashApiBackend(FlashApiConfig(url)).generate(_request(tmp_path))

    assert service.job(result.metadata["task_id"]) is None


async def test_a_busy_server_is_waited_out_and_then_asked_again(tmp_path):
    stub = StubWorker()
    stub.release.clear()
    service = _service(stub, tmp_path)
    with serving(service) as url:
        first = FlashApiBackend(FlashApiConfig(url, timeout_seconds=30))
        second = FlashApiBackend(FlashApiConfig(url, timeout_seconds=30))
        threading.Timer(0.3, stub.release.set).start()

        results = await asyncio.gather(
            first.generate(_request(tmp_path / "a")), second.generate(_request(tmp_path / "b"))
        )

    assert [r.duration_seconds for r in results] == [30.0, 30.0]
    assert len(stub.seen) == 2


async def test_a_server_that_stays_busy_runs_out_the_timeout(tmp_path, monkeypatch):
    stub = StubWorker()
    stub.release.clear()
    monkeypatch.setattr(flash_api_backend, "_busy_wait", lambda _response: 0.3)
    service = _service(stub, tmp_path)
    with serving(service) as url:
        assert service.submit(_take()) is not None
        with pytest.raises(GenerationTimeout):
            await FlashApiBackend(FlashApiConfig(url, timeout_seconds=1)).generate(
                _request(tmp_path)
            )
        stub.release.set()


def _take():
    return parse_take(
        {
            "caption": "x",
            "keyscale": "C major",
            "timesignature": "4",
            "duration": 30,
            "seed": 1,
            "bpm_band": [50, 100],
        }
    )


async def test_a_take_that_runs_past_the_timeout_raises(tmp_path):
    stub = StubWorker()
    stub.release.clear()
    with serving(_service(stub, tmp_path)) as url:
        with pytest.raises(GenerationTimeout):
            await FlashApiBackend(FlashApiConfig(url, timeout_seconds=1)).generate(
                _request(tmp_path)
            )
        stub.release.set()


async def test_a_take_the_server_failed_says_why(tmp_path):
    stub = StubWorker()
    stub.fail_with = "out of memory"
    with serving(_service(stub, tmp_path)) as url, pytest.raises(GenerationFailure) as raised:
        await FlashApiBackend(FlashApiConfig(url, timeout_seconds=30)).generate(_request(tmp_path))

    assert "out of memory" in raised.value.reason


async def test_a_wrong_token_is_a_refusal_not_a_hang(tmp_path, caplog):
    with serving(_service(StubWorker(), tmp_path, token=TOKEN)) as url:
        backend = FlashApiBackend(FlashApiConfig(url, "wrong", timeout_seconds=30))
        assert not await backend.is_available()
        with pytest.raises(GenerationFailure, match="refused the key"):
            await backend.generate(_request(tmp_path))

    assert "refused the key" in caplog.text and TOKEN not in caplog.text


async def test_a_server_that_does_not_answer_is_unavailable_and_generating_raises(tmp_path):
    backend = FlashApiBackend(
        FlashApiConfig(f"http://127.0.0.1:{_closed_port()}", timeout_seconds=5)
    )

    assert not await backend.is_available()
    with pytest.raises(httpx.TransportError):
        await backend.generate(_request(tmp_path))


async def test_a_host_without_flash_is_unavailable(tmp_path):
    service = FlashService(StubWorker(), ready=lambda: False, workdir=tmp_path / "svc")
    with serving(service) as url:
        assert not await FlashApiBackend(FlashApiConfig(url)).is_available()


_SHAPE = FilmShape(film_seconds=29.0, moment_seconds=16.0)


async def test_the_app_shapes_the_song_with_two_plain_requests(tmp_path):
    stub = StubWorker()
    stub.abc = _score()
    with serving(_service(stub, tmp_path)) as url:
        result = await FlashApiBackend(FlashApiConfig(url)).generate(
            _request(tmp_path, film_shape=_SHAPE)
        )

    score_run, song = stub.seen
    assert score_run.score_only and not score_run.score
    # Flash was held to 100 and wrote 120: the song is asked for at the tempo it is written in.
    assert (score_run.bpm_band, song.bpm_band, song.bpm) == ((50, 100), (50, 120), 120)
    assert song.score == result.metadata["score_path"].read_text()
    assert (score_run.caption, score_run.seed) == (song.caption, song.seed)
    kept = result.audio_path
    assert kept.with_suffix(".own.abc").read_text() == stub.abc
    assert kept.with_suffix(".shape.json").is_file()
    assert result.metadata["service_note"] == ""


async def test_another_films_song_may_come_between_the_score_and_the_music(tmp_path, monkeypatch):
    stub = StubWorker()
    stub.abc = _score()
    service = _service(stub, tmp_path)
    forget, others = service.forget, []

    def forget_and_let_another_in(job_id):
        # The app drops its score run just before it asks for the song.
        if not others:
            stub.release.clear()
            others.append(service.submit(_take()))
            threading.Timer(0.3, stub.release.set).start()
        return forget(job_id)

    monkeypatch.setattr(service, "forget", forget_and_let_another_in)
    with serving(service) as url:
        result = await FlashApiBackend(FlashApiConfig(url, timeout_seconds=30)).generate(
            _request(tmp_path, film_shape=_SHAPE)
        )

    assert others[0] is not None
    assert [bool(take.score) for take in stub.seen] == [False, False, True]
    assert result.audio_path.is_file()


@pytest.mark.parametrize(
    ("health", "missing"),
    [
        ({"status": "ok", "busy": False}, "at most 300 s"),
        ({"status": "ok", "busy": False, "any_length": True}, "isn't shaped to the film"),
    ],
)
async def test_an_older_service_makes_a_plain_song_and_the_log_says_what_is_missing(
    tmp_path, monkeypatch, caplog, health, missing
):
    stub = StubWorker()
    service = _service(stub, tmp_path)
    monkeypatch.setattr(service, "health", lambda: health)
    with serving(service) as url:
        backend = FlashApiBackend(FlashApiConfig(url))
        assert await backend.is_available()
        result = await backend.generate(_request(tmp_path, film_shape=_SHAPE))

    [plain] = stub.seen
    assert not plain.score_only and not plain.score
    said = [r.message for r in caplog.records if "older than the app" in r.message]
    assert len(said) == 1 and missing in said[0]
    assert result.metadata["service_note"] == said[0]


async def test_a_service_newer_than_the_app_is_asked_for_what_the_app_knows(tmp_path, monkeypatch):
    stub = StubWorker()
    stub.abc = _score()
    service = _service(stub, tmp_path)
    today = service.health()
    newer = today | {"contract": 7, "later": 1, "can": [*today["can"], "stems"]}
    monkeypatch.setattr(service, "health", lambda: newer)
    with serving(service) as url:
        result = await FlashApiBackend(FlashApiConfig(url)).generate(
            _request(tmp_path, film_shape=_SHAPE)
        )

    assert stub.seen[-1].score and result.metadata["service_note"] == ""


async def test_a_flash_that_hung_on_the_server_is_not_asked_again(tmp_path):
    stub = StubWorker()
    stub.fail_with = "timed out"
    with serving(_service(stub, tmp_path)) as url, pytest.raises(GenerationTimeout):
        await FlashApiBackend(FlashApiConfig(url)).generate(_request(tmp_path, film_shape=_SHAPE))

    assert len(stub.seen) == 1
