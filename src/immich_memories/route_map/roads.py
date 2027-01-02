"""The roads around a route by their surface, from OpenStreetMap through a server the owner chose.

No server is asked unless its address is in the settings. The request names whole squares of a
tenth of a degree, never the route. One question covers a day's route, its answer is kept with the
ground, and a server that still fails after a retry is left alone for an hour. Without an answer
the map says nothing of the surface, and the film goes on.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

import httpx
import numpy as np

from immich_memories.http_deadline import answer_by
from immich_memories.route_map.failures import failed_lately, remember_failure
from immich_memories.route_map.surfaces import WORDS
from immich_memories.tracks.line import Floats, Line

__all__ = [
    "MOST_SQUARES",
    "roads",
    "local_name",
    "CREDIT",
    "MapServer",
    "Road",
    "answer_kept",
    "answer_file",
    "hold_large_group",
    "keep_elements",
    "boxes",
    "roads_around",
    "squares_of",
]

_Got = TypeVar("_Got")

logger = logging.getLogger(__name__)

CREDIT = "© OpenStreetMap contributors"
_UNSAID = "A route map says nothing of the surface: %s"

_SQUARES_A_DEGREE = 10
# A route over more squares than this asks too much of a server that others use.
MOST_SQUARES = 80
_SERVER_S, _WAIT_S = 25, 30.0
_LARGEST_ANSWER = 32_000_000
_OVER_LIMIT = "this question exceeded the answer size limit"


class MapServer(str):
    """The first address stays the cache key for single and combined requests alike."""

    fallback: str

    def __new__(cls, address: str, fallback: str = "") -> MapServer:
        server = super().__new__(cls, address)
        server.fallback = fallback
        return server


@dataclass(frozen=True)
class Road:
    """A road of one surface, as OpenStreetMap names it, and its corners."""

    surface: str
    latitudes: Floats = field(repr=False)
    longitudes: Floats = field(repr=False)


class _NoAnswer(Exception):
    """The server can't say. It never says where."""


class _TooLarge(_NoAnswer):
    """The reply exceeded our limit. The server itself still answers."""


def local_name(tags: dict[str, Any], locale: str, key: str = "name") -> str:
    """Use a mapped translation when it exists, else the spelling on the ground."""
    language = locale.replace("_", "-").split("-")[0].lower()
    value = tags.get(f"{key}:{locale}") or tags.get(f"{key}:{language}") or tags.get(key)
    return value.strip() if isinstance(value, str) else ""


def roads_around(
    address: str, line: Line, folder: Path, *, client: httpx.Client | None = None
) -> list[Road]:
    """The roads of these surfaces near a line, or none where nobody can say."""
    squares = squares_of(line)
    if not address:
        return []
    if len(squares) > MOST_SQUARES:
        logger.warning(_UNSAID, "it goes over too large an area to ask about")
        return []
    question = "(" + "".join(f"{_ROADS}{box};" for box in boxes(squares)) + ");"
    return answer_kept(
        address, question, folder, lambda found: list(roads(found)), _UNSAID, client=client
    )


def _query(question: str) -> str:
    return f"[out:json][timeout:{_SERVER_S}];{question}out tags geom;"


def answer_file(address: str, question: str, folder: Path) -> Path:
    """The same cache key for a day's answer whether asked alone or with other days."""
    name = hashlib.sha256(f"{address}|{_query(question)}".encode()).hexdigest()
    return folder / f"{name}.roads"


def keep_elements(file: Path, elements: Sequence[dict[str, Any]]) -> None:
    """Save just one day's part of an already checked reply, including an empty answer."""
    _keep(file, json.dumps({"elements": elements}, ensure_ascii=False).encode())


def _servers(address: str) -> list[str]:
    if isinstance(address, MapServer) and address.fallback:
        return [address, address.fallback]
    return [address]


def _limit_file(server: str, question: str, folder: Path) -> Path:
    return answer_file(server, question, folder).with_suffix(".failed")


def hold_large_group(address: str, question: str, folder: Path, days: Sequence[str]) -> bool:
    """Hold the days of a group that exceeded our limit so drawing won't ask for each alone."""
    limited = False
    for server in _servers(address):
        if not failed_lately(_limit_file(server, question, folder)):
            continue
        limited = True
        for day in days:
            file = _limit_file(server, day, folder)
            if not failed_lately(file):
                remember_failure(file)
    return limited


def answer_kept(
    address: str,
    question: str,
    folder: Path,
    parse: Callable[[Sequence[dict[str, Any]]], list[_Got]],
    unsaid: str,
    *,
    client: httpx.Client | None = None,
) -> list[_Got]:
    """What `parse` makes of the server's answer, kept for the next film. Nothing where nobody can
    say; the log then says `unsaid` and never where."""
    kept = answer_file(address, question, folder)
    reason = "the server failed less than an hour ago"
    for number, server in enumerate(_servers(address)):
        ask = _asked if number else _asked_with_retry
        failed = folder / _failed_name(server)
        too_large = _limit_file(server, question, folder)
        try:
            if server == address and (content := _kept(kept)) is not None:
                return parse(_elements(content))
            if failed_lately(too_large):
                reason = _OVER_LIMIT
                continue
            if failed_lately(failed):
                continue
            content = ask(server, _query(question), client)
            got = parse(_elements(content))
            _keep(kept, content)
            return got
        except _TooLarge:
            reason = _OVER_LIMIT
            remember_failure(too_large)
        except (_NoAnswer, httpx.HTTPError, OSError, ValueError, TypeError, KeyError) as error:
            # The kind of error alone: its message could hold a place.
            reason = type(error).__name__
            remember_failure(failed)
    logger.warning(unsaid, reason)
    return []


def squares_of(line: Line) -> list[tuple[int, int]]:
    """The squares the line passes, as whole tenths of a degree from their south-west corner."""
    south = np.floor(line.latitudes * _SQUARES_A_DEGREE).astype(int)
    west = np.floor(line.longitudes * _SQUARES_A_DEGREE).astype(int)
    return sorted(set(zip(south.tolist(), west.tolist(), strict=True)))


_ROADS = f'way["highway"]["surface"~"^({"|".join(WORDS)})$"]'


def boxes(squares: Sequence[tuple[int, int]]) -> list[str]:
    """The squares, as the server takes them."""
    return [
        f"({_degrees(south)},{_degrees(west)},{_degrees(south + 1)},{_degrees(west + 1)})"
        for south, west in squares
    ]


def _degrees(square: int) -> str:
    return f"{square / _SQUARES_A_DEGREE:.1f}"


def _asked_with_retry(address: str, question: str, client: httpx.Client | None) -> bytes:
    try:
        return _asked(address, question, client)
    except (httpx.TimeoutException, TimeoutError):
        wait = 3
    except httpx.HTTPStatusError as error:
        if error.response.status_code not in (429, 502, 503, 504):
            raise
        delay = error.response.headers.get("Retry-After", "").strip()
        wait = min(int(delay), 10) if delay.isdecimal() else 3
    time.sleep(wait)
    return _asked(address, question, client)


def _asked(address: str, question: str, client: httpx.Client | None) -> bytes:
    """One request. It is posted, so that the squares stand in no log of addresses."""
    until = time.monotonic() + _WAIT_S
    with (
        nullcontext(client)
        if client is not None
        else httpx.Client(headers={"User-Agent": "immich-memories"}, timeout=_WAIT_S) as server,
        answer_by(until, server, "POST", address, data={"data": question}) as answer,
    ):
        answer.raise_for_status()
        body = bytearray()
        for part in answer.iter_bytes():
            if len(body) + len(part) > _LARGEST_ANSWER:
                raise _TooLarge
            body += part
    return bytes(body)


def _elements(content: bytes) -> list[dict[str, Any]]:
    answer = json.loads(content)
    # A server that ran out of time sends what it had, and says so here.
    if "remark" in answer:
        raise _NoAnswer
    return list(answer["elements"])


def roads(elements: Sequence[dict[str, Any]]) -> Iterator[Road]:
    for way in elements:
        surface = way.get("tags", {}).get("surface", "")
        corners = [corner for corner in way.get("geometry", ()) if corner]
        if surface not in WORDS or len(corners) < 2:
            continue
        yield Road(
            surface,
            np.array([corner["lat"] for corner in corners], float),
            np.array([corner["lon"] for corner in corners], float),
        )


def _kept(file: Path) -> bytes | None:
    file.parent.mkdir(parents=True, exist_ok=True)
    try:
        content = file.read_bytes()
        os.utime(file)
        return content
    except FileNotFoundError:
        return None


def _keep(file: Path, content: bytes) -> None:
    part = file.with_suffix(f".{os.getpid()}.partial")
    try:
        part.write_bytes(content)
        part.replace(file)
    except OSError:
        logger.debug("The roads around a route could not be kept", exc_info=True)


def _failed_name(address: str) -> str:
    return f"{hashlib.sha256(address.encode()).hexdigest()}.failed"
