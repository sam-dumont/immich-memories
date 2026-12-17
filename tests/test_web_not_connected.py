"""Before an Immich URL and key are saved, the library routes say so instead of failing."""

from __future__ import annotations

import logging

import pytest

from tests.web_api_fixtures import api_client, config_in


@pytest.mark.parametrize("route", ["/api/v1/people", "/api/v1/albums"])
def test_a_library_route_before_immich_is_set_up_answers_not_connected(tmp_path, caplog, route):
    client = api_client(config_in(tmp_path))

    with caplog.at_level(logging.WARNING):
        answer = client.get(route)

    assert answer.status_code == 409
    assert answer.json()["code"] == "immich_not_configured"
    assert "Settings" in answer.json()["detail"]
    assert "Traceback" not in caplog.text


def test_a_saved_url_without_a_key_is_still_not_connected(tmp_path):
    config = config_in(tmp_path)
    config.immich.url = "http://immich.invalid"

    answer = api_client(config).get("/api/v1/people")

    assert answer.status_code == 409
    assert answer.json()["code"] == "immich_not_configured"
