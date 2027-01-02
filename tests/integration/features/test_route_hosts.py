"""What a film with a route asks of others: the ground of its map, and the surface of the way."""

from __future__ import annotations

import http.server
import json
import re
import threading
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs

import cv2
import numpy as np
import pytest

from immich_memories.analysis.dynamic.units import Unit
from immich_memories.titles.map_look import BLUE, ON_PAPER
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import FilmSlice
from tests.integration.features.recordings import (
    race_files,
    stones_on_the_course,
)
from tests.integration.features.route_films import (
    AT_EITHER_END,
    RACE,
    RaceFilm,
    assert_a_whole_map,
    draws_what_it_says,
    frame_of,
    maps_of,
    race_films,
    shots_of,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own, with a recording")

# Photos through halfway give the map several stops and a long final stretch to ride.
_TO_HALFWAY = tuple(
    replace(picture, is_favorite=picture.is_favorite or picture.asset_id == "race-07")
    for picture in RACE[:13]
)
_MARK_COLOUR = ON_PAPER.marked


@pytest.fixture
def make(tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap) -> RaceFilm:
    return race_films(tmp_path, fake_immich, outbound_trap)


@pytest.mark.feature("tracks.route-map")
def test_a_film_whose_ground_may_not_be_asked_for_or_does_not_come_has_its_map_on_paper(make):
    off, _, _ = make(
        race_files(), name="off", again=False, tiles=False, ground=False, pictures=AT_EITHER_END
    )
    refused, _, _ = make(
        race_files(), name="refused", again=False, ground=False, pictures=AT_EITHER_END
    )

    # Whoever turned the ground off is told nothing, whoever wanted it why there is none.
    assert "plain paper" not in off.result.output
    assert "plain paper" in refused.result.output
    for film in (off, refused):
        [unit] = maps_of(film)
        assert_a_whole_map(film, unit)
        still = frame_of(film, film.starts_at(unit) + film.seconds_of(unit) - 1.8)
        assert (np.abs(still - BLUE.paper).max(axis=2) < 14).mean() > 0.8
        draws_what_it_says(film, film.starts_at(unit) + film.seconds_of(unit) - 1.8, 270)
    assert shots_of(off) == shots_of(refused)


@pytest.fixture
def road_server():
    """A server on this machine that knows one road of raw stones, or fails, and what it was asked."""
    asked: list[str] = []
    answers = {
        "/roads": (200, json.dumps(stones_on_the_course(20, 110)).encode()),
        "/ill": (504, b""),
    }

    class Roads(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            asked.append(parse_qs(body)["data"][0])
            status, answer = answers[self.path]
            self.send_response(status)
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *_: object) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Roads)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", asked
    server.shutdown()
    server.server_close()


def _marked(film: FilmSlice, unit: Unit) -> int:
    """How many light dots are on the line, which mark a stretch of it, when the map stands still."""
    frame = frame_of(film, film.starts_at(unit) + film.seconds_of(unit) - 1.8)
    light = (np.abs(frame - _MARK_COLOUR).max(axis=2) < 60).astype(np.uint8)
    line = np.abs(frame - ON_PAPER.line).max(axis=2) < 60
    count, piece, stats, _ = cv2.connectedComponentsWithStats(light, connectivity=8)
    dots = [n for n in range(1, count) if 3 <= stats[n, cv2.CC_STAT_AREA] <= 60]
    around = np.ones((7, 7), np.uint8)
    # The rims of the way and of letters are as light, but have the ground on one side.
    return sum(
        bool(
            line[(cv2.dilate((piece == n).astype(np.uint8), around) > 0) & (light == 0)].mean()
            > 0.5
        )
        for n in dots
    )


@pytest.mark.feature("tracks.route-map")
@pytest.mark.parametrize("answers", [True, False])
def test_a_named_server_adds_the_surface_and_a_failing_one_nothing(make, road_server, answers):
    address, asked = road_server
    named = {
        "IMMICH_MEMORIES_NETWORK__OVERPASS_URL": address + ("/roads" if answers else "/ill"),
    }

    film, _, _ = make(race_files(), again=False, env=named, pictures=_TO_HALFWAY)

    *_, unit = maps_of(film)
    assert_a_whole_map(film, unit)
    # The 5 km of stones have some thirty, of which the graph of the way has six.
    assert _marked(film, unit) > 20 if answers else _marked(film, unit) == 0
    # The film still ends on its last picture.
    order = shots_of(film)
    assert all(unit.beside[1] in order for unit in maps_of(film))
    # Each question once, except for one retry of the same question after a 504.
    if answers:
        assert 1 <= len(asked) == len(set(asked)) <= 2
    else:
        assert len(asked) == 2 and asked[0] == asked[1]
    # No place finer than a tenth of a degree.
    assert not any(re.search(r"\d\.\d\d", question) for question in asked)


@pytest.mark.feature("tracks.route-map")
def test_privacy_mode_asks_no_server_about_a_route(make, road_server):
    address, asked = road_server
    named = {"IMMICH_MEMORIES_NETWORK__OVERPASS_URL": address + "/roads"}
    make(race_files(), "--privacy-mode", again=False, env=named)
    assert asked == []
