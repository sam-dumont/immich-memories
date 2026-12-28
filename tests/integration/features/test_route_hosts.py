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
from immich_memories.titles.map_look import ON_PAPER
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    FilmSlice,
    colour_share,
)
from tests.integration.features.recordings import (
    race_files,
    stones_on_the_course,
)
from tests.integration.features.route_films import (
    MOVES,
    RACE,
    RaceFilm,
    frame_of,
    letters_on,
    maps_of,
    race_films,
    shots_of,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own, with a recording")

# With a second star half-way, the film has more photos of the way, and so more than one place
# for a map.
_TWO_PARTS = tuple(
    replace(picture, is_favorite=picture.is_favorite or picture.asset_id == "race-07")
    for picture in RACE
)
_MARK_COLOUR = ON_PAPER.marked


@pytest.fixture
def make(tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap) -> RaceFilm:
    return race_films(tmp_path, fake_immich, outbound_trap)


@pytest.mark.feature("tracks.route-map")
def test_a_film_whose_ground_may_not_be_asked_for_or_does_not_come_has_no_map(make):
    bare, _, _ = make({}, name="bare", again=False, tiles=False)
    off, _, _ = make(race_files(), name="off", again=False, tiles=False, ground=False)
    refused, _, _ = make(race_files(), name="refused", again=False, ground=False)

    # Nobody was asked, and the film is the one it is without a recording.
    assert not maps_of(off) and "route map" not in off.result.output
    assert shots_of(off) == shots_of(refused) == shots_of(bare)
    assert off.seconds == pytest.approx(bare.seconds, abs=0.1)
    # A map was planned here, and could not be drawn: its two photos follow each other.
    assert [refused.drawn(unit) for unit in maps_of(refused)] == [False]
    assert "without its route maps" in refused.result.output
    [unit] = maps_of(refused)
    before, after = unit.beside
    changes = refused.changes_at(before, after)
    assert colour_share(refused.frame_at(changes - 0.3), before) > 0.8
    assert colour_share(refused.frame_at(changes + 0.3), after) > 0.8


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
    """How much of the way has a light heart, which marks a stretch, when the map stands still."""
    frame = frame_of(film, film.starts_at(unit) + film.seconds_of(unit) - 1.8)
    light = (np.abs(frame - _MARK_COLOUR).max(axis=2) < 40).astype(np.uint8)
    # The rims of the way and of letters are as light, but thinner.
    return int(cv2.erode(light, np.ones((5, 5), np.uint8)).sum())


@pytest.mark.feature("tracks.route-map")
@pytest.mark.parametrize("answers", [True, False])
def test_a_named_server_adds_the_surface_and_a_failing_one_nothing(make, road_server, answers):
    address, asked = road_server
    named = {
        "IMMICH_MEMORIES_NETWORK__OVERPASS_URL": address + ("/roads" if answers else "/ill"),
    }

    film, _, _ = make(race_files(), again=False, env=named, pictures=_TWO_PARTS)

    whole = [unit for unit in maps_of(film) if unit.options["whole"]]
    between = [unit for unit in maps_of(film) if not unit.options["whole"]]
    assert len(whole) == 1 and len(between) == (1 if answers else 0)
    for unit in maps_of(film):
        assert (_marked(film, unit) > 300) is answers
    for unit in between:
        # It rides, stands still, and has its words for as long as it does.
        starts, ends = film.starts_at(unit), film.starts_at(unit) + film.seconds_of(unit)
        riding = [frame_of(film, starts + at) for at in (2.4, 3.4)]
        assert np.abs(riding[0] - riding[1]).mean() > MOVES
        standing = [frame_of(film, at) for at in (ends - 2.6, ends - 1.8)]
        assert np.abs(standing[0] - standing[1]).mean() < MOVES / 2
        assert letters_on(film, ends - 1.8) >= 3
    # The film still ends on its last picture.
    order = shots_of(film)
    assert all(unit.beside[1] in order for unit in maps_of(film))
    # For the surfaces and for the streets, each once, and no place finer than a tenth of a degree.
    assert 1 <= len(asked) == len(set(asked)) <= 2
    assert not any(re.search(r"\d\.\d\d", question) for question in asked)


@pytest.mark.feature("tracks.route-map")
def test_privacy_mode_asks_no_server_about_a_route(make, road_server):
    address, asked = road_server
    named = {"IMMICH_MEMORIES_NETWORK__OVERPASS_URL": address + "/roads"}
    make(race_files(), "--privacy-mode", again=False, env=named)
    assert asked == []
