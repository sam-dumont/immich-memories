"""One film drawn twice: where it was planned, and by a render worker in a process of its own.

The fixture library names its pictures in words. A worker takes only the ids Immich gives, so
`with_uuids` serves a library under such ids, in the same order, and `in_uuids` writes them into
anything a test hands to the app.

`by_a_worker` renders a finished film's saved cut once more, on a worker. `assert_same_picture`
then holds the two files against each other, frame by frame: their light and their colour.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from functools import cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID

import httpx
import numpy as np
import yaml

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import CliResult, UserHome
from tests.integration.features.film_slice import LENGTH_IS_THE_APPS, FilmSlice, _film, home_on
from tests.integration.features.hdr_films import film_format, frames_of, light_of, lightness
from tests.integration.features.hlg_days import hlg_days
from tests.integration.features.real_editor import SERVED
from tests.integration.features.recordings import race_pictures
from tests.integration.native_sharing.recording_proxy import _DROPPED
from tests.integration.worker_process import render_worker

__all__ = [
    "KNOWS_UUIDS",
    "assert_same_picture",
    "by_a_worker",
    "in_uuids",
    "made_with_a_worker",
    "with_uuids",
]

_WORD = re.compile(r"[\w-]+")
_HEX = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# WHY: x264 doesn't always encode the same frames the same. In 10 bits, 40 runs of one command gave
# 20 files. In 8 bits, one frame of a film came out differently in 5 of 42 encodes on GitHub's
# machines, from frames that were equal to the last pixel. Lossless ones decode to what went in, so
# the two films can be held against each other to the pixel, the clips between the steps included.
_THE_SAME_EACH_TIME = """
from immich_memories.processing import encoding_plan as _encoding

_encoding.intermediate_encoding_plan.__kwdefaults__["lossless"] = True
_with_loss = _encoding.quality_args
_encoding.quality_args = lambda encoder, crf: (
    ["-qp", "0"] if encoder == "libx264" else _with_loss(encoder, crf)
)
"""
# WHY: the scripted producers answer from the fixture library by its own names.
KNOWS_UUIDS = (
    _THE_SAME_EACH_TIME
    + """
from tests.integration.features import scripted_producers as _producers
from tests.integration.features.worker_films import in_uuids as _in_uuids

for _known in (_producers._PICTURES, _producers._STILL_OF_CLIP):
    _known |= {_in_uuids(key): picture for key, picture in _known.items()}
"""
)


@cache
def _uuids() -> dict[str, str]:
    """An id for each picture and clip, in the order of their names: a film breaks ties by it."""
    from tests.integration.features.runner_films import RUNNERS
    from tests.integration.features.test_face_run_in_a_film import _SMILING

    # The videos that give a film its HDR have the same names in every library that has them.
    videos = hlg_days(date(2024, 8, 21), 38)
    pictures = (*SERVED.values(), *race_pictures(), *_SMILING, *videos, *RUNNERS)
    names = {name for one in pictures for name in (one.asset_id, one.live_video_id) if name}
    names |= {f"{picture.asset_id}-motion" for picture in pictures}
    return {name: str(UUID(int=n + 1)) for n, name in enumerate(sorted(names))}


@cache
def _names() -> dict[str, str]:
    return {number: name for name, number in _uuids().items()}


def in_uuids(text: str) -> str:
    """The text with each picture's name as its id."""
    return _WORD.sub(lambda word: _uuids().get(word[0], word[0]), text)


def _in_names(text: str) -> str:
    return _HEX.sub(lambda number: _names().get(number[0], number[0]), text)


@dataclass(frozen=True, slots=True)
class _Served:
    """What `make_film` needs of a server."""

    base_url: str
    api_key: str


@contextmanager
def with_uuids(server: FakeImmichServer) -> Iterator[_Served]:
    """The same library, whose pictures have ids like Immich's own."""
    with httpx.Client(timeout=120, trust_env=False) as client:
        front = ThreadingHTTPServer(("127.0.0.1", 0), _renaming(server.base_url, client))
        front.daemon_threads = True
        thread = threading.Thread(target=front.serve_forever, daemon=True)
        thread.start()
        try:
            yield _Served(f"http://127.0.0.1:{front.server_port}", server.api_key)
        finally:
            front.shutdown()
            front.server_close()
            thread.join()


def _renaming(upstream: str, client: httpx.Client) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args) -> None:
            """Silent: a request line is no use in a test log."""

        def _forward(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length)
            if "json" in (self.headers.get("Content-Type") or ""):
                body = _in_names(body.decode()).encode()
            skipped = _DROPPED | {"content-length", "accept-encoding"}
            headers = {k: v for k, v in self.headers.items() if k.lower() not in skipped}
            url = upstream + _in_names(self.path)
            answer = client.request(self.command, url, headers=headers, content=body)
            content = answer.content
            if "json" in answer.headers.get("content-type", ""):
                content = in_uuids(content.decode()).encode()
            self.send_response(answer.status_code)
            for key, value in answer.headers.multi_items():
                if key.lower() not in _DROPPED | {"content-length", "content-encoding"}:
                    self.send_header(key, value)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(content)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = _forward

    return Handler


@contextmanager
def _with_a_worker(
    home: UserHome, folder: Path, before: str, env: Mapping[str, str] | None
) -> Iterator[None]:
    """This home's films are drawn by a worker of its own, and by nothing else."""
    config, token = yaml.safe_load(home.config_path.read_text()), token_urlsafe(32)
    # Without a graphics chip, and Live Photos at the size of this tier, as here.
    env = {
        "IMMICH_MEMORIES_RENDER_WORKER_HARDWARE_BACKEND": "none",
        "IMMICH_MEMORIES_TIER": config["tier"],
    } | dict(env or {})
    env |= {"HOME": str(folder / "home")}
    before = _THE_SAME_EACH_TIME + before
    with render_worker(folder, config["immich"]["url"], token, before=before, env=env) as url:
        render = {"worker_base_url": url, "worker_token": token, "fallback_to_local": False}
        home.write_config(config | {"render": render})
        try:
            yield
        finally:
            home.write_config(config)
    left = [path for path in folder.glob("**/*") if path.suffix in {".mp4", ".jpg", ".private"}]
    assert not left, "the worker kept some of the film"


def by_a_worker(made: FilmSlice, *, before: str = "", env: Mapping[str, str] | None = None) -> Path:
    """The saved film as a render worker draws it. `before` and `env` are for its process."""
    with _with_a_worker(made.home, made.home.root.with_name("worker"), before, env):
        again = made.again()
    # Nothing was drawn on the way: the units came from the worker.
    assert not made.drawings.with_name("drawings-again").exists(), "the app drew the film itself"
    assert "effect is left out" not in again.result.output, again.result.explain()
    return again.film


def made_with_a_worker(
    root: Path, server: _Served, *args: str, before: str = "", env: Mapping[str, str]
) -> tuple[CliResult, Path]:
    """`generate <args>` with effects on, in a home of its own whose films a worker draws."""
    home = home_on(root / "home", server, dict(env))
    config = yaml.safe_load(home.config_path.read_text())
    home.write_config(config | {"effects": {"level": "auto"}})
    with _with_a_worker(home, root / "worker", before, None):
        # Its length is one the app might have chosen, as `make_film`'s.
        result, film = _film(
            home,
            ("generate", *args, "--no-music"),
            LENGTH_IS_THE_APPS + KNOWS_UUIDS,
            root / "drawn",
        )
    assert not (root / "drawn").exists(), "the app drew the film itself"
    return result, film


def assert_same_picture(film: Path, other: Path, transfer: str) -> None:
    """The two films have the same frames, in light and in colour. A failure says how far apart
    they are at most, in codes of 1024 and in lightness of 100 over a whole frame."""
    assert film_format(film) == film_format(other)
    ours, theirs = frames_of(film), frames_of(other)
    assert len(ours) == len(theirs), (len(ours), len(theirs))
    pixels = np.abs(ours - theirs)
    apart = pixels.mean(axis=(1, 2))
    where = np.flatnonzero(apart.any(axis=1))
    whole = [light_of(frames, transfer).mean(axis=(1, 2)) for frames in (ours, theirs)]
    looks = [np.array([lightness(float(light)) for light in lights]) for lights in whole]
    said = {
        "frames": len(ours),
        "codes": np.round(apart.max(axis=0), 3).tolist(),
        "frame": int(apart.max(axis=1).argmax()),
        # One frame, or a stretch from one key frame to the next? A step here and there, or a part?
        "apart": [len(where), *where[[0, -1]].tolist()] if len(where) else [0],
        "pixels": [int(pixels.any(axis=-1).sum(axis=(1, 2)).max()), int(pixels.max())],
        "lightness": round(float(np.abs(looks[0] - looks[1]).max()), 3),
    }
    print("drawn twice", transfer, json.dumps(said))
    assert not apart.any(), said
