"""Roads by their surface: what a server is asked, what is kept, and when nobody is asked."""

from __future__ import annotations

import json
import re
import socket
import threading
import time
from urllib.parse import parse_qs

import httpx
import numpy as np
import pytest

from immich_memories.route_map import roads as roads_module
from immich_memories.route_map.roads import roads_around
from tests.route_map.scenes import winding

ADDRESS = "http://roads.test/api/interpreter"
LINE = winding(12)


def way(surface="sett", **tags):
    corners = [{"lat": -30.0, "lon": -20.0}, {"lat": -30.01, "lon": -20.0}]
    return {"tags": {"surface": surface, **tags}, "geometry": corners}


class Server:
    def __init__(self, *ways, status=200, body=None):
        self.asked: list[str] = []
        self._status = status
        self._body = json.dumps({"elements": ways}).encode() if body is None else body

    def __call__(self, request):
        assert request.url.query == b""
        self.asked.append(parse_qs(request.content.decode())["data"][0])
        return httpx.Response(self._status, content=self._body)


@pytest.fixture
def ask(tmp_path):
    def asked(server, *, line=LINE, address=ADDRESS):
        client = httpx.Client(transport=httpx.MockTransport(server))
        return roads_around(address, line, tmp_path, client=client)

    return asked


def test_whole_squares_are_asked_for_and_never_the_route(ask):
    server = Server(way())
    [road] = ask(server)

    assert road.surface == "sett"
    [question] = server.asked
    assert "sett" in question and "asphalt" not in question
    boxes = re.findall(r"\(([-\d.,]+)\);", question)
    assert boxes and all(re.fullmatch(r"(-?\d+\.\d,?){4}", box) for box in boxes)
    for latitude, longitude in zip(LINE.latitudes, LINE.longitudes, strict=True):
        assert any(
            south <= latitude <= north and west <= longitude <= east
            for south, west, north, east in (map(float, box.split(",")) for box in boxes)
        )


def test_a_route_is_asked_about_once(ask):
    first, again = Server(way()), Server()

    assert len(ask(first)) == len(ask(again)) == 1
    assert again.asked == []


@pytest.mark.parametrize(
    ("server", "attempts"),
    [
        (Server(status=429), 2),
        (Server(status=504), 2),
        (Server(body=b"<html>"), 1),
        (Server(body=b'{"elements": [], "remark": "runtime error: Query timed out"}'), 1),
        (Server({"tags": {"surface": "sett"}, "geometry": [{"lat": 1}, {"lat": 2}]}), 1),
    ],
)
def test_a_server_that_fails_is_left_alone_for_a_while(ask, server, attempts, caplog, monkeypatch):
    # WHY: the retry delay would hold up the test.
    monkeypatch.setattr(roads_module.time, "sleep", lambda _: None)
    assert ask(server) == []
    assert "nothing of the surface" in caplog.text
    caplog.clear()

    assert ask(server) == []

    assert len(server.asked) == attempts
    # The second film without its surface says so too.
    assert "nothing of the surface" in caplog.text
    assert "roads.test" not in caplog.text


def test_nobody_is_asked_without_an_address_or_about_half_a_continent(ask, caplog):
    server = Server(way())

    assert ask(server, address="") == []
    # Nobody chose a server: nothing is missing.
    assert not caplog.records
    assert ask(server, line=winding(1_500)) == []
    assert "too large an area" in caplog.text
    assert server.asked == []


def test_an_answer_that_cannot_be_kept_still_counts(ask, monkeypatch, caplog):
    def full(*_):
        raise OSError("no space left")

    # WHY: a full disk can't be had in a test.
    monkeypatch.setattr("immich_memories.route_map.roads.Path.write_bytes", full)
    server = Server(way())

    assert len(ask(server)) == len(ask(server)) == 1
    assert len(server.asked) == 2
    assert "nothing of the surface" not in caplog.text


def test_a_road_keeps_its_place_out_of_its_repr(ask):
    [road] = ask(Server(way("gravel")))
    assert road.surface == "gravel"
    assert "30" not in repr(road)
    assert np.allclose(road.latitudes, [-30.0, -30.01])


def test_a_server_that_never_finishes_its_answer_costs_no_more_than_the_wait(
    tmp_path, monkeypatch, caplog
):
    # WHY: exercise both request deadlines without sleeping between them.
    monkeypatch.setattr(roads_module.time, "sleep", lambda _: None)
    monkeypatch.setattr(roads_module, "_WAIT_S", 0.5)
    over = threading.Event()

    def trickle(listening):
        connection, _ = listening.accept()
        with connection:
            connection.recv(65536)
            # Its headers never end, a byte now and then.
            connection.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
            while not over.wait(0.05):
                try:
                    connection.sendall(b"x")
                except OSError:
                    return

    with socket.create_server(("127.0.0.1", 0)) as listening:
        threading.Thread(target=trickle, args=(listening,), daemon=True).start()
        address = f"http://127.0.0.1:{listening.getsockname()[1]}/"
        started = time.monotonic()
        client = httpx.Client(timeout=10, trust_env=False)
        found = roads_around(address, LINE, tmp_path, client=client)
        took = time.monotonic() - started
        over.set()

    assert found == []
    assert took < 5
    assert "says nothing of the surface: TooLate" in caplog.text
