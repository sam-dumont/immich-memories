"""The owner answers, corrects and clears a film's event from its page."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from immich_memories.analysis.events.records import Event, events_by_picture, join, keep_event
from immich_memories.db import open_store
from immich_memories.operations.storyboard import PLAN_FILE
from tests.web_api_fixtures import PLAN, api_client, config_in, save_run

RUN = "20261007_120000_aaaa"
PATH = f"/api/v1/runs/{RUN}/event"
SPAN = datetime(2024, 6, 21, 9), datetime(2024, 6, 21, 19)
SHOWN = ["lake-1", "garden-1"]


def _film(tmp_path, *, one_day: bool = True, memory_type: str = "special_day"):
    config = config_in(tmp_path)
    attempt = save_run(config, RUN, memory_type=memory_type)
    assert attempt is not None
    if one_day:
        plan = json.loads(json.dumps(PLAN))
        plan["carriers"][1]["taken"] = "2024-06-21T12:15:00"
        (attempt / PLAN_FILE).write_text(json.dumps(plan))
    return config, api_client(config)


def _known(config, **fields) -> Event:
    store = open_store(config)
    return join(store, keep_event(store, Event(*SPAN, **fields)), SHOWN, SPAN)


def test_a_question_is_offered_and_yes_makes_it_the_films_event(tmp_path):
    config, client = _film(tmp_path)
    page = "https://oakford.example/trail"
    _known(config, status="question", source="search", choices=("Oakford Trail",), page=page)

    asked = client.get(PATH).json()
    assert (asked["name"], asked["choices"], asked["page"]) == (None, ["Oakford Trail"], page)

    answered = client.post(PATH, json={"name": "Oakford Trail"}).json()
    assert (answered["name"], answered["choices"]) == ("Oakford Trail", [])
    assert answered["source"] == "owner"
    assert sorted(answered["pictures"]) == sorted(SHOWN)
    assert client.get(PATH).json() == answered


def test_no_is_kept_and_look_again_forgets_it(tmp_path):
    config, client = _film(tmp_path)
    _known(config, status="question", source="search", choices=("Oakford Trail",))

    refused = client.post(PATH, json={"name": None}).json()
    assert (refused["name"], refused["choices"], refused["looked"]) == (None, [], True)

    assert client.post(PATH, json={"again": True}).json()["looked"] is False
    assert events_by_picture(open_store(config), SHOWN) == {}


def test_an_event_nobody_looked_for_can_still_be_named(tmp_path):
    _config, client = _film(tmp_path)
    assert client.get(PATH).json()["looked"] is False

    assert client.post(PATH, json={"name": "  Oakford   Fair "}).json()["name"] == "Oakford Fair"


def test_one_picture_is_taken_out(tmp_path):
    config, client = _film(tmp_path)
    _known(config, name="Oakford Trail", status="proven", source="signs")

    left = client.post(PATH, json={"not_of_it": "garden-1"}).json()

    assert (left["name"], left["pictures"]) == ("Oakford Trail", ["lake-1"])
    assert client.post(PATH, json={"not_of_it": "garden-1"}).status_code == 404


@pytest.mark.parametrize("film", [{"one_day": False}, {"memory_type": "trip"}])
def test_a_film_of_more_than_one_outing_has_no_event_to_name(tmp_path, film):
    _config, client = _film(tmp_path, **film)

    assert client.get(PATH).json()["days"] == []
    assert client.post(PATH, json={"name": "Oakford Trail"}).status_code == 409


def test_an_unknown_run_is_not_found(tmp_path):
    assert api_client(config_in(tmp_path)).get(PATH).status_code == 404
