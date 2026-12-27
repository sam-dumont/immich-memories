"""A request ends at its deadline, whatever the server is sending."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator

import httpx
import pytest

from immich_memories.analysis.events.search import DuckDuckGo, SearchUnavailable, read_page
from immich_memories.http_deadline import TooLate, answer_by

_HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n"


class Server:
    """A real one, since only a real connection can be shut. It sends `at_once`, then a byte
    now and then for longer than any test waits."""

    def __init__(self) -> None:
        self.at_once = b""
        self.trickles = True
        self.hung_up = threading.Event()
        self._listening = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._listening.getsockname()[1]}/"
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                connection, _ = self._listening.accept()
            except OSError:
                return
            with connection:
                connection.recv(65536)
                try:
                    connection.sendall(self.at_once)
                    for _ in range(600 if self.trickles else 0):
                        connection.sendall(b"x")
                        time.sleep(0.05)
                except OSError:
                    self.hung_up.set()

    def close(self) -> None:
        self._listening.close()


@pytest.fixture
def server() -> Iterator[Server]:
    made = Server()
    yield made
    made.close()


@pytest.fixture
def client() -> Iterator[httpx.Client]:
    with httpx.Client(timeout=10, trust_env=False) as made:
        yield made


@pytest.mark.parametrize(
    "at_once", [b"HTTP/1.1 200 OK\r\nX-Slow: ", _HEAD], ids=["headers", "body"]
)
def test_a_server_that_trickles_is_hung_up_on(server, client, at_once):
    server.at_once = at_once
    started = time.monotonic()

    with pytest.raises(TooLate), answer_by(started + 0.3, client, "GET", server.url) as answer:
        answer.read()

    assert time.monotonic() - started < 5
    assert server.hung_up.wait(5)


def test_an_answer_in_time_is_whole_and_a_second_one_has_its_own_time(server, client):
    server.at_once, server.trickles = _HEAD + b"hello", False

    for _ in range(2):
        with answer_by(time.monotonic() + 5, client, "GET", server.url) as answer:
            assert answer.read() == b"hello"


def test_nothing_is_asked_when_the_time_is_up_already(server, client):
    late = time.monotonic() - 1
    with pytest.raises(TooLate), answer_by(late, client, "GET", server.url):
        pass


def test_a_server_that_is_not_there_is_not_too_late(client):
    until = time.monotonic() + 30
    with pytest.raises(httpx.ConnectError), answer_by(until, client, "GET", "http://127.0.0.1:1/"):
        pass


def test_the_event_search_and_its_pages_hang_up_on_headers_that_trickle(server, client):
    server.at_once = b"HTTP/1.1 200 OK\r\nX-Slow: "
    started = time.monotonic()

    search = DuckDuckGo(client, server.url, until=started + 0.3)
    with pytest.raises(SearchUnavailable, match="too long"):
        search.search("anything", "gb-en")
    until = time.monotonic() + 0.3
    assert read_page(client, server.url, until=until, allowed=lambda _url: True) is None

    assert time.monotonic() - started < 5
