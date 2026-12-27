"""The Flash service: what it accepts, one take at a time, and how a take is run."""

from __future__ import annotations

import threading
import time
import wave
from pathlib import Path

import pytest

from immich_memories.audio.generators import flash_backend
from immich_memories.audio.generators.ace_step_model_choice import HostMemory, flash_rungs
from immich_memories.audio.generators.base import GenerationFailure
from immich_memories.audio.generators.flash_service import (
    BadTake,
    FlashService,
    Take,
    default_runner,
    parse_take,
    read_token,
)

VALID = {
    "caption": "solo piano, warm",
    "keyscale": "C major",
    "timesignature": "4",
    "duration": 30,
    "seed": 7,
    "bpm_band": [50, 100],
}


def test_a_complete_request_becomes_a_take():
    take = parse_take(VALID | {"mood": "calm", "style": "piano"})

    assert take.duration == 30.0
    assert take.bpm_band == (50, 100)
    assert take.fields()["keyscale"] == "C major"


def test_without_a_band_the_take_gets_its_moods_own():
    take = parse_take({k: v for k, v in VALID.items() if k != "bpm_band"} | {"mood": "calm"})

    assert take.bpm_band == (50, 100)


def test_a_style_that_owns_its_tempo_keeps_it_whatever_the_mood():
    body = {k: v for k, v in VALID.items() if k != "bpm_band"}

    assert parse_take(body | {"mood": "calm", "style": "dnb"}).bpm_band == (160, 176)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"caption": ""}, "caption"),
        ({"caption": 3}, "caption"),
        ({"keyscale": "H sharp"}, "keyscale"),
        ({"timesignature": "5"}, "timesignature"),
        ({"duration": 2}, "duration"),
        ({"duration": float("inf")}, "duration"),
        ({"duration": True}, "duration"),
        ({"seed": -1}, "seed"),
        ({"seed": "7"}, "seed"),
        ({"bpm_band": [100, 50]}, "bpm_band"),
        ({"bpm_band": [50]}, "bpm_band"),
        ({"bpm_band": [10, 500]}, "bpm_band"),
        ({"mood": "Calm; rm -rf"}, "mood"),
    ],
)
def test_a_bad_field_is_refused_by_name(change, message):
    with pytest.raises(BadTake, match=message):
        parse_take(VALID | change)


def test_a_body_that_is_not_an_object_is_refused():
    with pytest.raises(BadTake):
        parse_take(["caption"])


def test_flats_are_accepted_in_either_spelling():
    assert parse_take(VALID | {"keyscale": "Bb major"}).keyscale == "Bb major"
    assert parse_take(VALID | {"keyscale": "B♭ minor"}).keyscale == "B♭ minor"


def _wav(path: Path, seconds: float) -> dict:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\0\0" * int(8000 * seconds))
    return {"audio_path": str(path), "seconds": seconds, "bpm": 80, "planned_bpm": 90.0}


def _wait(job, state="done"):
    deadline = time.monotonic() + 5
    while job.state != state and time.monotonic() < deadline:
        time.sleep(0.01)
    assert job.state == state


def test_a_take_runs_and_leaves_its_audio_until_it_is_forgotten(tmp_path):
    service = FlashService(lambda take, out: _wav(out, take.duration), workdir=tmp_path)

    job = service.submit(parse_take(VALID))
    assert job is not None
    _wait(job)

    assert job.describe()["result"]["bpm"] == 80
    assert job.audio_path.is_file()
    assert service.forget(job.id)
    assert not job.audio_path.exists()
    assert service.job(job.id) is None


def test_a_second_take_while_one_runs_is_refused_and_the_next_is_taken_after(tmp_path):
    release = threading.Event()

    def slow(take: Take, out: Path) -> dict:
        release.wait(5)
        return _wav(out, 5)

    service = FlashService(slow, workdir=tmp_path)
    first = service.submit(parse_take(VALID))
    assert first is not None
    assert service.health()["busy"] is True

    assert service.submit(parse_take(VALID)) is None
    assert not service.forget(first.id)  # a running take cannot be dropped

    release.set()
    _wait(first)
    assert service.submit(parse_take(VALID)) is not None


def test_a_failed_take_says_why_without_the_workers_own_words(tmp_path):
    def broken(take: Take, out: Path) -> dict:
        raise GenerationFailure("Flash worker failed: /secret/path", reason="out of memory")

    service = FlashService(broken, workdir=tmp_path)
    job = service.submit(parse_take(VALID))
    assert job is not None
    _wait(job, "failed")

    assert job.describe()["error"] == "out of memory"
    # The state shows before the lock is let go, so wait for the worker thread to finish.
    deadline = time.monotonic() + 5
    while service.health()["busy"] and time.monotonic() < deadline:
        time.sleep(0.01)
    assert service.health()["busy"] is False


def test_an_unexpected_error_names_its_type_only(tmp_path):
    def broken(take: Take, out: Path) -> dict:
        raise OSError("/Users/someone/secret")

    service = FlashService(broken, workdir=tmp_path)
    job = service.submit(parse_take(VALID))
    assert job is not None
    _wait(job, "failed")

    assert job.describe()["error"] == "OSError"


def test_finished_takes_expire(tmp_path):
    service = FlashService(lambda _take, out: _wav(out, 5), workdir=tmp_path, retain_seconds=0.0)
    first = service.submit(parse_take(VALID))
    assert first is not None
    _wait(first)
    time.sleep(0.05)

    second = service.submit(parse_take(VALID))
    assert second is not None
    assert service.job(first.id) is None


def test_health_reports_a_host_without_flash_as_unavailable(tmp_path):
    service = FlashService(lambda _take, _out: {}, ready=lambda: False, workdir=tmp_path)

    assert service.health()["status"] == "unavailable"


def test_the_token_comes_from_a_file_before_the_variable(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text("from-file\n")

    assert read_token(
        {"FLASH_SERVICE_TOKEN_FILE": str(token_file), "FLASH_SERVICE_TOKEN": "x"}
    ) == ("from-file")
    assert read_token({"FLASH_SERVICE_TOKEN": " from-env "}) == "from-env"
    assert read_token({}) is None


def test_the_runner_tells_the_worker_the_take_and_falls_to_the_lighter_rung(tmp_path, monkeypatch):
    # WHY: the worker loads 10 GB of weights; the rungs are what a Max Mac gets.
    calls = []

    def fake_worker(python, payload, timeout):
        calls.append((python, payload, timeout))
        if len(calls) == 1:
            raise GenerationFailure("x", reason="out of memory")
        return {"audio_path": payload["output"], "seconds": 30.0}

    monkeypatch.setattr(flash_backend, "run_worker", fake_worker)
    runner = default_runner(
        99,
        rungs=lambda: flash_rungs(HostMemory(unified_gib=128.0, chip="Apple M5 Max")),
        python=lambda: tmp_path / "python",
    )

    result = runner(parse_take(VALID | {"keyscale": "Bb major"}), tmp_path / "take.wav")

    assert result["seconds"] == 30.0
    assert [c[1]["staged"] for c in calls] == [False, True]
    assert calls[1][1]["keyscale"] == "B♭ major"
    assert calls[1][1]["bpm_band"] == [50, 100]
    assert calls[1][1]["output"] == str(tmp_path / "take.wav")
    # The configured timeout, and more for the length asked.
    assert calls[0][2] == 99 + 30 * 30


def test_the_runner_gives_up_with_the_last_reason_when_every_rung_fails(tmp_path, monkeypatch):
    def fake_worker(python, payload, timeout):
        raise GenerationFailure("x", reason="CUDA error")

    monkeypatch.setattr(flash_backend, "run_worker", fake_worker)
    runner = default_runner(
        1,
        rungs=lambda: flash_rungs(HostMemory(unified_gib=16.0, chip="Apple M2")),
        python=lambda: tmp_path / "python",
    )

    with pytest.raises(GenerationFailure, match="x") as raised:
        runner(parse_take(VALID), tmp_path / "t.wav")
    assert raised.value.reason == "CUDA error"


def test_the_runner_says_so_when_flash_is_not_installed(tmp_path):
    runner = default_runner(1, rungs=lambda: (), python=lambda: None)

    with pytest.raises(GenerationFailure) as raised:
        runner(parse_take(VALID), tmp_path / "t.wav")
    assert "not installed" in raised.value.reason


def test_a_run_can_ask_for_the_score_alone_or_play_a_given_one():
    alone = parse_take(VALID | {"score_only": True})
    given = parse_take(VALID | {"score": "X:1\nK:C\nC4|", "bpm": 96})

    assert alone.fields()["score_only"] is True and "score" not in alone.fields()
    assert given.fields()["score"] == "X:1\nK:C\nC4|" and given.fields()["bpm"] == 96
    assert parse_take(VALID).fields().keys() == VALID.keys()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"score_only": "yes"}, "score_only"),
        ({"score": "", "bpm": 96}, "score"),
        ({"score": 3, "bpm": 96}, "score"),
        ({"score": "X:1"}, "bpm"),
        ({"bpm": 96}, "score"),
        ({"score": "X:1", "bpm": 96.5}, "bpm"),
        ({"score": "X:1", "bpm": 140}, "bpm"),
        ({"score": "X:1", "bpm": 96, "score_only": True}, "score_only"),
    ],
)
def test_a_score_that_cannot_be_played_as_asked_is_refused(change, message):
    with pytest.raises(BadTake, match=message):
        parse_take(VALID | change)


def test_a_field_the_service_does_not_know_is_refused_by_name():
    with pytest.raises(BadTake, match="does not know: later, shape"):
        parse_take(VALID | {"shape": {"film_seconds": 60}, "later": 1})
    with pytest.raises(BadTake) as refused:
        parse_take(VALID | {"not/a field": 1})
    assert "not/a field" not in str(refused.value)


def test_a_given_score_and_its_tempo_reach_the_worker(tmp_path, monkeypatch):
    asked = []

    def fake_worker(python, payload, timeout):
        asked.append(payload)
        return {"abc": payload["score"], "bpm": payload["bpm"]}

    # WHY: the worker loads 10 GB of weights.
    monkeypatch.setattr(flash_backend, "run_worker", fake_worker)
    runner = default_runner(
        1,
        rungs=lambda: flash_rungs(HostMemory(unified_gib=128.0, chip="Apple M5 Max")),
        python=lambda: tmp_path / "python",
    )

    runner(parse_take(VALID | {"score": "X:1\nK:C\nC4|", "bpm": 96}), tmp_path / "t.wav")

    assert asked[0]["score"] == "X:1\nK:C\nC4|" and asked[0]["bpm"] == 96
    assert "score_only" not in asked[0]
