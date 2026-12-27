"""A map card fetches the tiles of its coming frames while the current frame renders.

A local tile server answers every request after a fixed delay, so the tests see what a
render worker on a real network sees. Nothing here reaches a real tile host.
"""

from __future__ import annotations

import hashlib
import io
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import httpx
import pytest
from PIL import Image, ImageDraw

from immich_memories.titles import map_animation, map_renderer, map_tiles

_LATENCY = 0.03
_ENCODE = 0.002
_AHEAD = map_animation._LOOKAHEAD_VIEWS


class _SlowTileServer:
    """Serves one tile after ``latency`` seconds and counts the requests per path.

    The first ``silent_first`` requests of a path get no answer until the server closes, and
    ``trickle`` seconds pass before each tenth of a tile.
    """

    def __init__(
        self,
        latency: float,
        fail_first: int = 0,
        failure: int = 503,
        silent_first: int = 0,
        trickle: float = 0,
    ) -> None:
        image = Image.new("RGB", (256, 256), (40, 80, 120))
        ImageDraw.Draw(image).rectangle((0, 0, 127, 127), fill=(180, 40, 90))
        encoded = io.BytesIO()
        image.save(encoded, "JPEG")
        body = encoded.getvalue()
        self.requests: dict[str, int] = {}
        self.ahead_seen: list[int] = []
        self._closing = threading.Event()
        lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                with lock:
                    server.requests[self.path] = server.requests.get(self.path, 0) + 1
                    attempt = server.requests[self.path]
                    server.ahead_seen.append(len(map_animation.tile_cache.ahead))
                if attempt <= silent_first:
                    server._closing.wait()
                    return
                time.sleep(latency)
                if attempt <= fail_first:
                    self.send_response(failure)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                step = -(-len(body) // 10) if trickle else len(body)
                for start in range(0, len(body), step):
                    time.sleep(trickle)
                    self.wfile.write(body[start : start + step])

            def log_message(self, *_args):
                pass

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._http.serve_forever, daemon=True)
        self.url = f"http://127.0.0.1:{self._http.server_port}/{{z}}/{{y}}/{{x}}"

    def __enter__(self) -> _SlowTileServer:
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self._closing.set()
        self._http.shutdown()
        self._http.server_close()
        self._thread.join()


class _TimedEncoder:
    """Stands in for FFmpeg and its stderr reader: hashes each frame and notes the tile cache."""

    returncode = 0
    stderr = None
    frames: list[str] = []
    ahead_seen: list[int] = []
    # Per frame written: the tiles it drew, and every tile stored or asked for by then.
    drawn: list[frozenset[str]] = []
    requested: list[frozenset[str]] = []
    unreachable: list[bool] = []

    def __init__(self, *_args, **_kwargs):
        self.stdin = self

    def write(self, data):
        type(self).frames.append(hashlib.sha256(data).hexdigest())
        cache = map_animation.tile_cache
        type(self).ahead_seen.append(len(cache.ahead))
        type(self).drawn.append(cache.in_view)
        type(self).unreachable.append(cache.unreachable)
        # dict.copy and set.copy are single steps, safe against the fetching threads.
        type(self).requested.append(frozenset(cache.content.copy()) | cache.ahead.copy())
        time.sleep(_ENCODE)
        return len(data)

    def close(self):
        pass

    def wait(self):
        return 0

    def start(self):
        return self

    def stop(self):
        return ""


@pytest.fixture
def card(monkeypatch, tmp_path):
    # WHY: the FFmpeg encode is replaced by a fixed per-frame cost; its frames are hashed.
    monkeypatch.setattr(map_animation.subprocess, "Popen", _TimedEncoder)
    # WHY: the stderr reader thread needs a real encoder pipe.
    monkeypatch.setattr(map_animation, "StderrDrain", _TimedEncoder)
    map_animation.tile_cache.clear()

    def render(server: _SlowTileServer, lookahead: int) -> list[str]:
        # WHY: point the card at the local slow tile server instead of the satellite host.
        monkeypatch.setattr(map_animation, "_SAT_URL", server.url)
        monkeypatch.setattr(map_animation, "_LOOKAHEAD_VIEWS", lookahead)
        _TimedEncoder.frames = []
        _TimedEncoder.ahead_seen = []
        _TimedEncoder.drawn = []
        _TimedEncoder.requested = []
        _TimedEncoder.unreachable = []
        map_animation.tile_cache.clear()
        map_animation.create_map_move_video(
            (10.0, 20.0), (10.9, 21.3), "", tmp_path / "card.mp4", 4.0, 320, 180, 15
        )
        return _TimedEncoder.frames

    yield render
    map_animation.tile_cache.clear()


def _frames_that_waited_on_unrequested_tiles() -> list[int]:
    """Frames whose tiles were not all stored or asked for when the frame before was done.

    Frame N renders right after frame N-1 is written, so a tile missing from that
    snapshot is one frame N had to start fetching itself, and wait for.
    """
    drawn, requested = _TimedEncoder.drawn, _TimedEncoder.requested
    return [n for n in range(1, len(drawn)) if not drawn[n] <= requested[n - 1]]


def test_after_the_first_view_no_frame_waits_on_a_tile_nobody_asked_for(
    card, tmp_path, monkeypatch
):
    from immich_memories.processing import memory_budget

    # WHY: a real cgroup file fixture fixes the tile cache's budget on every runner.
    (tmp_path / "memory.max").write_text(str(4 * 2**30))
    monkeypatch.setattr(memory_budget, "_CGROUP", tmp_path)
    with _SlowTileServer(_LATENCY) as server:
        frame_by_frame = card(server, lookahead=0)
        waited_frame_by_frame = _frames_that_waited_on_unrequested_tiles()
    with _SlowTileServer(_LATENCY) as server:
        frames = card(server, lookahead=_AHEAD)
        waited_ahead = _frames_that_waited_on_unrequested_tiles()

    assert frames == frame_by_frame
    assert sum(server.requests.values()) >= 40
    # Frame by frame, the camera keeps reaching tiles that no one has asked for yet.
    assert len(waited_frame_by_frame) >= 5
    # Fetching ahead, every frame's tiles were on their way before it started.
    assert waited_ahead == []


def test_no_tile_is_fetched_twice_in_a_card(card):
    with _SlowTileServer(_LATENCY) as server:
        card(server, lookahead=_AHEAD)

    assert server.requests and set(server.requests.values()) == {1}


def test_fetching_ahead_keeps_the_three_attempts_and_never_doubles_them(card):
    with _SlowTileServer(0.005, fail_first=2) as server:
        frames = card(server, lookahead=_AHEAD)

    assert frames
    assert server.requests and set(server.requests.values()) == {3}


def test_tiles_fetched_ahead_stay_inside_the_tile_cache_budget(card, tmp_path, monkeypatch):
    from immich_memories.processing import memory_budget

    # WHY: a real cgroup file fixture leaves the tile cache room for six decoded tiles.
    (tmp_path / "memory.max").write_text(str(6 * 256 * 256 * 4 * 32))
    monkeypatch.setattr(memory_budget, "_CGROUP", tmp_path)
    with _SlowTileServer(0) as server:
        expected = card(server, lookahead=0)
    with _SlowTileServer(_LATENCY) as server:
        frames = card(server, lookahead=_AHEAD)

    assert map_animation.tile_cache.limit == 6 * 256 * 256 * 4
    assert frames == expected
    seen = server.ahead_seen + _TimedEncoder.ahead_seen
    assert max(seen) <= 6
    assert max(seen) > 0
    assert set(server.requests.values()) == {1}


def test_a_card_that_ends_leaves_no_fetch_running(card):
    with _SlowTileServer(_LATENCY) as server:
        card(server, lookahead=_AHEAD)
        requested = dict(server.requests)
        time.sleep(4 * _LATENCY)

    assert server.requests == requested
    assert not map_animation.tile_cache.ahead
    assert {urlparse(url).path for url in map_animation.tile_cache.content} <= set(requested)


_FOREVER = 10**9


@pytest.mark.parametrize("failure", [403, 404])
def test_a_card_stops_asking_a_tile_host_that_refuses(card, failure):
    with _SlowTileServer(0, fail_first=_FOREVER, failure=failure) as server:
        frames = card(server, lookahead=_AHEAD)

    # The card still renders every frame, on the grey fallback, after a handful of asks.
    assert len(frames) == 60
    assert all(_TimedEncoder.unreachable[1:])
    assert 0 < sum(server.requests.values()) <= 8
    assert set(server.requests.values()) == {1}


def test_a_card_gives_up_on_a_tile_host_that_keeps_failing(card):
    with _SlowTileServer(0, fail_first=_FOREVER) as server:
        frames = card(server, lookahead=_AHEAD)

    # Three attempts for the tiles the first frame asked for, then nothing more.
    assert len(frames) == 60
    assert set(server.requests.values()) <= {1, 2, 3}
    assert sum(server.requests.values()) <= 3 * 24


def test_a_card_stops_asking_a_tile_host_that_refuses_the_connection(card, monkeypatch):
    from immich_memories.titles.map_tiles import _tile_client

    attempts = []
    get = _tile_client.get

    def counted(url, **kwargs):
        attempts.append(url)
        return get(url, **kwargs)

    # WHY: a refused connection never reaches a server, so the client side counts the tries.
    monkeypatch.setattr(_tile_client, "get", counted)
    server = _SlowTileServer(0)
    # Nothing listens on port 1, and no test is ever given it. A free port that is closed again
    # can go to something that listens and never answers.
    server.url = "http://127.0.0.1:1/{z}/{y}/{x}"
    frames = card(server, lookahead=_AHEAD)

    assert len(frames) == 60
    assert 0 < len(attempts) <= 8


def test_a_tile_that_fails_once_is_fetched_again_and_the_card_keeps_its_map(card, monkeypatch):
    from immich_memories.titles.map_tiles import _tile_client

    with _SlowTileServer(0) as server:
        expected = card(server, lookahead=_AHEAD)
        failed: list[str] = []
        get = _tile_client.get

        def blip(url, **kwargs):
            if not failed:
                failed.append(url)
                raise httpx.ReadError("connection reset by peer")
            return get(url, **kwargs)

        # WHY: a reset on one request is a client-side error; the tile server cannot send one.
        monkeypatch.setattr(_tile_client, "get", blip)
        frames = card(server, lookahead=_AHEAD)

    assert failed
    assert not any(_TimedEncoder.unreachable)
    assert frames == expected


class _SilentTileServer:
    """Accepts every connection and never sends a byte, until it closes."""

    def __init__(self) -> None:
        self._listener = socket.create_server(("127.0.0.1", 0), backlog=128)
        self._held: list[socket.socket] = []
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self.url = f"http://127.0.0.1:{self._listener.getsockname()[1]}/{{z}}/{{y}}/{{x}}"

    def _accept(self) -> None:
        while True:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                return
            self._held.append(connection)

    @property
    def requests(self) -> int:
        # A request that timed out closes its connection, so each request opens a new one.
        return len(self._held)

    def __enter__(self) -> _SilentTileServer:
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        # Shut down first: closing alone does not wake a blocked accept on Linux.
        try:
            self._listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # macOS refuses to shut a listening socket down, and wakes accept on close.
        self._listener.close()
        for connection in self._held:
            connection.close()


# What "it hangs" means here: hundreds of times the limit below, so a busy machine passes.
_HANG_SECONDS = 120


def _finishes(work):
    """Run ``work`` on its own thread, so a fetch that waits forever fails instead of hanging."""
    results = []
    thread = threading.Thread(target=lambda: results.append(work()), daemon=True)
    thread.start()
    thread.join(_HANG_SECONDS)
    assert results, "still waiting for a tile server that never answers"
    return results[0]


@pytest.fixture
def tile_limit(monkeypatch):
    def limit(seconds: float) -> None:
        # WHY: the shipped limit is seconds long. raising=False: without a limit these tests
        # must show the wait, not a missing name.
        monkeypatch.setattr(map_tiles, "_TILE_TIMEOUT", httpx.Timeout(seconds), raising=False)

    map_tiles.tile_cache.clear()
    yield limit
    map_tiles.tile_cache.clear()


def test_a_moving_card_ends_on_its_fallback_when_the_tile_host_never_answers(card, tile_limit):
    tile_limit(0.2)
    with _SilentTileServer() as server:
        frames = _finishes(lambda: card(server, lookahead=_AHEAD))

    assert len(frames) == 60
    assert all(_TimedEncoder.unreachable[1:])


def test_the_look_ahead_ends_when_the_tile_host_never_answers(tile_limit):
    tile_limit(0.2)

    def look_ahead(url: str) -> bool:
        renderer = map_tiles.CachedStaticMap(320, 180, url_template=url)
        with map_tiles.TilePrefetcher(renderer) as prefetch:
            prefetch.ahead(renderer.tile_urls(20.0, 10.0, 12))
        return map_tiles.tile_cache.unreachable

    with _SilentTileServer() as server:
        assert _finishes(lambda: look_ahead(server.url))

    assert not map_tiles.tile_cache.ahead


def test_a_still_card_ends_on_its_fallback_when_the_tile_host_never_answers(
    tile_limit, monkeypatch
):
    tile_limit(0.2)
    with _SilentTileServer() as server:
        # WHY: point the card at the local silent server instead of the satellite host.
        monkeypatch.setitem(map_renderer.MAP_STYLES, "satellite", server.url)
        array = _finishes(lambda: map_renderer.render_trip_map_array([(10.0, 20.0)], 1920, 1080))
        asked = server.requests

    assert array.shape == (1080, 1920, 3)
    # The solid fallback colour.
    assert (array[0, 0] * 255).round().tolist() == [40, 50, 60]
    # The view needs 40 tiles or more; waiting three times for each would take minutes.
    assert asked < 20


def test_a_failed_still_card_leaves_the_next_one_its_map(tile_limit, monkeypatch):
    # WHY: point the cards at local tile servers instead of the satellite host.
    with _SlowTileServer(0, fail_first=_FOREVER, failure=403) as server:
        monkeypatch.setitem(map_renderer.MAP_STYLES, "satellite", server.url)
        failed = map_renderer.render_location_card("Somewhere", 320, 180, lat=10.0, lon=20.0)
    with _SlowTileServer(0) as server:
        monkeypatch.setitem(map_renderer.MAP_STYLES, "satellite", server.url)
        drawn = map_renderer.render_location_card("Somewhere", 320, 180, lat=10.0, lon=20.0)

    assert len(failed.getcolors(320 * 180)) == 1
    assert len(drawn.getcolors(320 * 180)) > 1


def test_a_failed_still_card_names_no_tile_in_its_output(tile_limit, monkeypatch, caplog, capsys):
    caplog.set_level("INFO", logger="immich_memories")
    with _SlowTileServer(0, fail_first=_FOREVER) as server:
        # WHY: point the card at a local failing server instead of the satellite host.
        monkeypatch.setitem(map_renderer.MAP_STYLES, "satellite", server.url)
        map_renderer.render_location_card("Somewhere", 320, 180, lat=10.0, lon=20.0)
        paths = list(server.requests)

    printed = capsys.readouterr()
    said = caplog.text + printed.out + printed.err
    assert "Map tile fetch failed" in said
    # A tile's path is its place on the map.
    assert paths and not [path for path in paths if path in said]


def test_a_tile_whose_first_request_goes_silent_is_asked_again(tile_limit, monkeypatch):
    def still(url: str) -> bytes:
        # WHY: point the card at a local tile server instead of the satellite host.
        monkeypatch.setitem(map_renderer.MAP_STYLES, "satellite", url)
        return map_renderer.render_location_card(
            "Somewhere", 320, 180, lat=10.0, lon=20.0
        ).tobytes()

    with _SlowTileServer(0) as server:
        expected = still(server.url)
    map_tiles.tile_cache.clear()
    tile_limit(2.0)
    with _SlowTileServer(0, silent_first=1) as server:
        drawn = _finishes(lambda: still(server.url))

    assert drawn == expected
    assert min(server.requests.values()) >= 2


def test_a_slow_connection_that_keeps_sending_gets_its_tiles(tile_limit, monkeypatch):
    """The limit is on silence: a tile may take longer than it as long as bytes arrive."""
    tile_limit(3.0)
    with _SlowTileServer(0, trickle=0.4) as server:
        # WHY: point the card at a local slow server instead of the satellite host.
        monkeypatch.setitem(map_renderer.MAP_STYLES, "satellite", server.url)
        started = time.monotonic()
        drawn = map_renderer.render_location_card("Somewhere", 320, 180, lat=10.0, lon=20.0)
        took = time.monotonic() - started

    assert took > 3.0
    assert len(drawn.getcolors(320 * 180)) > 1
