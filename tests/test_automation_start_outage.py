"""A nightly run that begins while Immich restarts waits for it, then makes its film."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from immich_memories.automation.models import AutoOutcome
from immich_memories.automation.runner import AutoRunner, StartedAutoRun
from immich_memories.automation.start_outage import remember_immich_answered
from immich_memories.config.loader import Config
from immich_memories.preflight import CheckStatus
from immich_memories.preflight_immich import check_immich
from immich_memories.web.trigger import register_trigger_routes, run_accepted
from tests.immich_fakes import ImmichWire
from tests.immich_outage import MINUTE, OutageClock, RestartingImmich, use

ANSWERS = {
    "/api/server/version": {"major": 3, "minor": 0, "patch": 0},
    "/api/api-keys/me": {"permissions": ["all"]},
    "/api/users/me": {
        "id": "00000000-0000-4000-8000-000000000001",
        "email": "owner@immich.test",
        "name": "Owner",
    },
    "/api/timeline/buckets": [],
}


class RestartingLibrary(RestartingImmich):
    """An empty library that says who it is once it answers."""

    refused_key = False

    def _answer(self, request: httpx.Request) -> httpx.Response:
        if self.is_away:
            return super()._answer(request)
        if self.refused_key:
            return httpx.Response(401, json={"message": "Invalid API key"})
        self.served.append(request.url.path)
        return httpx.Response(200, json=ANSWERS[request.url.path])


@pytest.fixture(params=["auto", "v3"])
def config(tmp_path: Path, request) -> Config:
    return Config(
        immich={
            "url": "http://immich.test:2283/",
            "api_key": "test-key",
            "api_version": request.param,
        },
        cache={"database": str(tmp_path / "test.db"), "directory": str(tmp_path / "cache")},
        automation={
            "detect_person_spotlight": False,
            "detect_groups": False,
            "detect_person_monthly": False,
            "detect_trips": False,
            "detect_holidays": False,
            "detect_albums": False,
        },
    )


def _immich(monkeypatch, **away) -> RestartingLibrary:
    immich = RestartingLibrary(OutageClock(), **away)
    use(monkeypatch, immich)
    return immich


@pytest.mark.parametrize("refuses", [True, False], ids=["refused", "503"])
@pytest.mark.feature("automation.start-outlives-immich-restart")
def test_the_night_waits_and_then_chooses(monkeypatch, config, refuses):
    immich = _immich(monkeypatch, away=(0, 7 * MINUTE), refuses=refuses)
    remember_immich_answered(config)
    runner = AutoRunner(config)

    result = runner.run_one(force=True)

    # The library is empty: getting as far as saying so is the choice having been made.
    assert (result.outcome, result.reason) == (AutoOutcome.SKIPPED, "no eligible candidates")
    assert 7 * MINUTE <= immich.clock.now < 8 * MINUTE
    assert "/api/timeline/buckets" in immich.served
    attempt = runner.state.get_last_attempt()
    said = [event["message"] for event in attempt.phase_events]
    assert any("immich.waiting" in line and "limit=15" in line for line in said), said


def test_an_immich_that_goes_away_during_the_choice_is_waited_for(monkeypatch, config):
    immich = _immich(monkeypatch)
    answer = immich._answer

    def leaves_at_the_choice(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/timeline/buckets" and immich.away is None:
            immich.away = (immich.clock.now, immich.clock.now + 5 * MINUTE)
        return answer(request)

    immich.wire = ImmichWire(leaves_at_the_choice)
    use(monkeypatch, immich)
    remember_immich_answered(config)

    result = AutoRunner(config).run_one(force=True)

    assert result.outcome is AutoOutcome.SKIPPED
    assert immich.clock.now >= 5 * MINUTE


def test_an_immich_that_stays_away_ends_the_night_with_nothing_counted(monkeypatch, config):
    immich = _immich(monkeypatch, away=(0, float("inf")))
    remember_immich_answered(config)
    runner = AutoRunner(config)

    result = runner.run_one(force=True)

    assert (result.outcome, result.reason) == (AutoOutcome.FAILED, "Immich preflight failed")
    assert "15 minutes" in (result.error or "")
    assert 15 * MINUTE <= immich.clock.now < 17 * MINUTE
    assert runner.db.last_pacing_auto_run() is None
    assert runner.state.consecutive_failures_by_key() == {}


def test_an_address_that_never_answered_fails_at_once(monkeypatch, config):
    immich = _immich(monkeypatch)
    assert check_immich(config).status is not CheckStatus.ERROR
    AutoRunner(config).run_one(force=True)
    immich.away = (0, float("inf"))
    config.immich.url = "http://wrong.test:2283"
    before = immich.clock.now

    result = AutoRunner(config).run_one(force=True)

    assert result.reason == "Immich preflight failed"
    assert immich.clock.now == before


def test_a_refused_key_fails_at_once(monkeypatch, config):
    immich = _immich(monkeypatch)
    remember_immich_answered(config)
    immich.refused_key = True

    result = AutoRunner(config).run_one(force=True)

    assert result.reason == "Immich preflight failed"
    assert immich.clock.now == 0


def test_a_check_somebody_asked_for_answers_at_once(monkeypatch, config):
    immich = _immich(monkeypatch, away=(0, float("inf")))
    remember_immich_answered(config)

    assert check_immich(config).status is CheckStatus.ERROR
    assert AutoRunner(config).suggest(limit=1) == []
    assert AutoRunner(config).run_one(dry_run=True).outcome is AutoOutcome.FAILED
    assert immich.clock.now == 0


def test_a_working_night_makes_the_next_one_wait(monkeypatch, config):
    immich = _immich(monkeypatch)
    AutoRunner(config).run_one(force=True)
    immich.away = (immich.clock.now, immich.clock.now + 7 * MINUTE)

    assert AutoRunner(config).run_one(force=True).outcome is AutoOutcome.SKIPPED
    assert immich.clock.now >= 7 * MINUTE


def test_a_trigger_is_answered_before_the_wait_and_a_second_one_is_refused_during_it(
    monkeypatch, config
):
    """The caller gets its 202 at once, so no timeout of its own makes it call twice."""
    immich = _immich(monkeypatch, away=(0, 7 * MINUTE))
    remember_immich_answered(config)
    config.server.trigger_token = "workflow-token"  # noqa: S105
    # WHY: replaces the config file the server reads on every request.
    monkeypatch.setattr("immich_memories.web.trigger.get_config", lambda: config)
    accepted: list[StartedAutoRun] = []
    app = FastAPI()
    register_trigger_routes(app, submit=accepted.append)
    client = TestClient(app, headers={"x-api-key": "workflow-token"})

    first = client.post("/api/trigger")
    assert (first.status_code, immich.clock.now) == (202, 0)

    during: list[httpx.Response] = []
    answer = immich._answer

    def asks_again_during_the_wait(request: httpx.Request) -> httpx.Response:
        if immich.is_away and immich.clock.now > MINUTE and not during:
            during.append(client.post("/api/trigger"))
            during.append(client.get(first.json()["status_url"]))
        return answer(request)

    immich.wire = ImmichWire(asks_again_during_the_wait)
    use(monkeypatch, immich)
    result = run_accepted(accepted[0])

    second, status = during
    assert second.status_code == 409
    assert second.json()["attempt_id"] == first.json()["attempt_id"]
    assert (status.json()["state"], status.json()["phase"]) == ("running", "discovery")
    assert len(accepted) == 1
    assert result.outcome is AutoOutcome.SKIPPED
