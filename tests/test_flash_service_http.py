"""The Flash service over real HTTP, with a stub in place of the Flash worker."""

from __future__ import annotations

import io
import time
import wave
from collections.abc import Iterator

import httpx
import pytest

from immich_memories.audio.generators.flash_contract import KEY_PROBE, FlashContract
from immich_memories.audio.generators.flash_service import FlashService
from tests.flash_service_fakes import StubWorker, serving

TAKE = {
    "caption": "solo piano, warm",
    "keyscale": "C major",
    "timesignature": "4",
    "duration": 30,
    "seed": 7,
    "bpm_band": [50, 100],
}
TOKEN = "s3cret-token"  # noqa: S105


@pytest.fixture
def stub() -> StubWorker:
    return StubWorker()


def _serve(service: FlashService) -> Iterator[httpx.Client]:
    with serving(service) as url, httpx.Client(base_url=url, timeout=5) as client:
        yield client


@pytest.fixture
def client(stub, tmp_path) -> Iterator[httpx.Client]:
    yield from _serve(FlashService(stub, ready=lambda: True, workdir=tmp_path))


@pytest.fixture
def guarded(stub, tmp_path) -> Iterator[httpx.Client]:
    yield from _serve(FlashService(stub, token=TOKEN, ready=lambda: True, workdir=tmp_path))


def _until(client: httpx.Client, job_id: str, headers=None) -> dict:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        body = client.get(f"/v1/takes/{job_id}", headers=headers).json()
        if body["state"] != "running":
            return body
        time.sleep(0.02)
    raise AssertionError("the take never finished")


def test_a_take_goes_in_as_a_job_and_comes_out_as_a_wav_of_the_asked_length(client, stub):
    started = client.post("/v1/takes", json=TAKE)
    assert started.status_code == 202
    job_id = started.json()["id"]

    done = _until(client, job_id)
    assert done["state"] == "done" and done["result"]["bpm"] == 80
    audio = client.get(f"/v1/takes/{job_id}/audio")
    assert audio.headers["content-type"] == "audio/wav"
    with wave.open(io.BytesIO(audio.content)) as wav:
        assert wav.getnframes() / wav.getframerate() == 30
    assert stub.seen[0].bpm_band == (50, 100)

    assert client.delete(f"/v1/takes/{job_id}").status_code == 200
    assert client.get(f"/v1/takes/{job_id}").status_code == 404


def test_a_second_take_while_one_runs_gets_a_busy_answer_with_a_retry_time(client, stub):
    stub.release.clear()
    first = client.post("/v1/takes", json=TAKE)
    assert first.status_code == 202
    assert client.get("/health").json()["busy"] is True

    second = client.post("/v1/takes", json=TAKE)

    assert second.status_code == 409
    assert second.json()["error"] == "busy"
    assert int(second.headers["retry-after"]) > 0
    stub.release.set()
    _until(client, first.json()["id"])
    assert client.post("/v1/takes", json=TAKE).status_code == 202


def test_the_audio_of_a_take_still_running_is_not_ready(client, stub):
    stub.release.clear()
    job_id = client.post("/v1/takes", json=TAKE).json()["id"]

    assert client.get(f"/v1/takes/{job_id}/audio").status_code == 409
    stub.release.set()
    _until(client, job_id)


@pytest.mark.parametrize(
    ("content", "status"),
    [
        (b"not json", 400),
        (b'{"caption": ""}', 400),
        (b"[]", 400),
        (b"x" * (1024 * 1024 + 1), 413),
    ],
)
def test_a_bad_request_is_refused_and_starts_nothing(client, stub, content, status):
    response = client.post("/v1/takes", content=content)

    assert response.status_code == status
    assert stub.seen == []
    assert client.get("/health").json()["busy"] is False


def test_an_unknown_take_or_route_is_not_found(client):
    assert client.get("/v1/takes/nope").status_code == 404
    assert client.post("/elsewhere", json=TAKE).status_code == 404
    assert client.delete("/v1/takes/nope").status_code == 404


def test_health_answers_without_a_token_and_everything_else_needs_it(guarded, stub):
    assert guarded.get("/health").status_code == 200
    assert guarded.post("/v1/takes", json=TAKE).status_code == 401
    wrong = guarded.post("/v1/takes", json=TAKE, headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401
    assert stub.seen == []

    headers = {"Authorization": f"Bearer {TOKEN}"}
    started = guarded.post("/v1/takes", json=TAKE, headers=headers)
    assert started.status_code == 202
    assert _until(guarded, started.json()["id"], headers)["state"] == "done"


def test_a_host_without_flash_answers_health_as_unavailable(stub, tmp_path):
    service = FlashService(stub, ready=lambda: False, workdir=tmp_path)
    for client in _serve(service):
        response = client.get("/health")

        assert response.status_code == 503
        assert response.json()["status"] == "unavailable"


def test_a_score_run_answers_with_its_score_and_has_no_audio(client, stub):
    stub.abc = "X:1\nK:C\nz32|\n"
    job_id = client.post("/v1/takes", json=TAKE | {"score_only": True}).json()["id"]

    result = _until(client, job_id)["result"]

    assert result["abc"] == stub.abc and result["bpm"] == 80
    assert "audio_path" not in result
    assert client.get(f"/v1/takes/{job_id}/audio").status_code == 409
    assert client.delete(f"/v1/takes/{job_id}").status_code == 200


def test_all_a_run_produced_comes_back_but_where_it_was_written(client):
    job_id = client.post("/v1/takes", json=TAKE).json()["id"]

    assert _until(client, job_id)["result"] == {
        "seconds": 30.0,
        "bpm": 80,
        "planned_bpm": 90.0,
        "planned_caption": "a piano",
        "abc": "",
    }


def test_the_score_of_an_hour_of_music_fits_in_a_request(client, stub):
    score = "X:1\nK:C\n" + "C2E2G2c2|" * 30_000

    answer = client.post("/v1/takes", json=TAKE | {"score": score, "bpm": 96})

    assert answer.status_code == 202
    _until(client, answer.json()["id"])
    assert stub.seen[0].score == score


def test_a_field_from_a_newer_app_is_refused_and_starts_nothing(client, stub):
    answer = client.post("/v1/takes", json=TAKE | {"shape": {"film_seconds": 60}})

    assert answer.status_code == 400 and "shape" in answer.json()["error"]
    assert stub.seen == []


def test_an_app_from_before_1_3_still_gets_its_song(client, stub):
    """The body 1.2.0 sends and the answers it reads, written out as they were."""
    body = {
        "caption": "solo piano, warm",
        "keyscale": "Bb major",
        "timesignature": "4",
        "duration": 30,
        "seed": 7,
        "bpm_band": [50, 100],
        "mood": "calm",
        "style": "piano",
    }
    health = client.get("/health").json()
    assert health["status"] == "ok" and health["any_length"] is True

    started = client.post("/v1/takes", json=body)
    done = _until(client, started.json()["id"])

    assert started.status_code == 202 and done["state"] == "done"
    assert {"seconds", "bpm", "planned_bpm", "planned_caption"} <= done["result"].keys()
    assert client.get(f"/v1/takes/{done['id']}/audio").content[:4] == b"RIFF"


def test_health_says_which_contract_it_speaks_and_what_it_can_do(client):
    contract = FlashContract.of(client.get("/health").json())

    assert contract.version == 2
    assert contract.behind() == ""


def test_a_key_can_be_tried_without_asking_for_a_song(guarded, client, stub):
    right = {"Authorization": f"Bearer {TOKEN}"}

    assert guarded.get(KEY_PROBE).status_code == 401
    assert guarded.get(KEY_PROBE, headers=right).status_code == 404
    assert client.get(KEY_PROBE).status_code == 404
    assert stub.seen == []
