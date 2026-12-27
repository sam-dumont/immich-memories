"""How many shots an event holds: one wedding, race, concert or weekend.

A film across weeks counts a picture as its own shot once it is five minutes from the others
(`planning.distinct_shots`). That starves an event, where a start line, a podium or a first dance
is over in five minutes and photographed from every side. Here a picture taken close to another
counts too when it looks different, up to `SHOTS_PER_SPELL` in five minutes and `SHOTS_PER_HOUR`
in an hour, so one busy hour can't fill the film.

The look is the thumbhash Immich already sends with every picture: about 25 bytes that draw it as
a blur. Nothing is downloaded. The other way round, a picture that looks the same as any other
shot of the event never counts, however far apart they were taken: a tripod left running all
afternoon is one shot.
"""

from __future__ import annotations

import base64
import binascii
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime
from functools import lru_cache
from typing import Any

import numpy as np

SHOTS_PER_HOUR = 8
SHOTS_PER_SPELL = 4
SPELL_SECONDS = 300.0
# Pressing the button twice is one shot, whatever the camera swung past.
MIN_GAP_SECONDS = 5.0
# Distances between two looks. Photos of one view seconds apart sit around the first, photos of an
# event taken hours apart mostly past it; the second is where two views stop looking alike.
SAME_LOOK = 0.07
OTHER_LOOK = 0.15

_GRID = 8


def event_shots(shots: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The shots of an event, earliest first.

    Each row has a ``taken`` datetime and a ``thumbhash``. A picture Immich gave no thumbhash is
    not counted: nothing says it shows anything new.
    """
    kept: list[tuple[Mapping[str, Any], np.ndarray]] = []
    hours: Counter[datetime] = Counter()
    for shot in sorted(shots, key=lambda row: row["taken"].timestamp()):
        look = look_of(shot.get("thumbhash"))
        hour = shot["taken"].replace(minute=0, second=0, microsecond=0)
        if look is None or hours[hour] >= SHOTS_PER_HOUR or not _is_new(shot, look, kept):
            continue
        kept.append((shot, look))
        hours[hour] += 1
    return [shot for shot, _look in kept]


def _is_new(
    shot: Mapping[str, Any], look: np.ndarray, kept: Sequence[tuple[Mapping[str, Any], np.ndarray]]
) -> bool:
    in_this_spell = 0
    for other, theirs in kept:
        apart = abs((shot["taken"] - other["taken"]).total_seconds())
        close = apart < SPELL_SECONDS
        in_this_spell += close
        if (
            apart < MIN_GAP_SECONDS
            or in_this_spell >= SHOTS_PER_SPELL
            or _distance(look, theirs) < (OTHER_LOOK if close else SAME_LOOK)
        ):
            return False
    return True


def is_event_shot(
    taken: datetime, thumbhash: str | None, kept: Sequence[tuple[datetime, str | None]]
) -> bool:
    """Whether a picture is a shot of its own beside the ones an event's film holds.

    The length's rule (`event_shots`) as the edit asks it, one picture at a time. A kept shot
    with no readable look says nothing about a picture five minutes away, and refuses a nearer one.
    """
    look = look_of(thumbhash)
    if look is None:
        return False
    seen = [({"taken": when}, look_of(theirs)) for when, theirs in kept]
    if any(
        theirs is None and abs((taken - row["taken"]).total_seconds()) < SPELL_SECONDS
        for row, theirs in seen
    ):
        return False
    return _is_new({"taken": taken}, look, [(row, had) for row, had in seen if had is not None])


def _distance(left: np.ndarray, right: np.ndarray) -> float:
    return float(np.sqrt(np.mean((left - right) ** 2)))


@lru_cache(maxsize=4096)
def look_of(thumbhash: str | None) -> np.ndarray | None:
    """The blur a thumbhash draws, 8 by 8: its light, then its two colour channels at half weight.

    None for a missing or broken hash. The format is Evan Wallace's ThumbHash: the average of each
    channel in a five-byte header, then its cosine terms at four bits each.
    """
    try:
        raw = base64.b64decode((thumbhash or "") + "=" * (-len(thumbhash or "") % 4))
    except (binascii.Error, ValueError):
        return None
    if len(raw) < 5:
        return None
    first, second = int.from_bytes(raw[:3], "little"), int.from_bytes(raw[3:5], "little")
    transparent, landscape = first >> 23, second >> 15
    short, long = max(3, second & 7), 5 if transparent else 7
    terms = _terms(raw[6 if transparent else 5 :])
    light = _channel(
        (first & 63) / 63,
        (first >> 18 & 31) / 31,
        (long, short) if landscape else (short, long),
        terms,
    )
    yellow = _channel((first >> 6 & 63) / 31.5 - 1, (second >> 3 & 63) / 63 * 1.25, (3, 3), terms)
    red = _channel((first >> 12 & 63) / 31.5 - 1, (second >> 9 & 63) / 63 * 1.25, (3, 3), terms)
    return np.stack([light, yellow / 2, red / 2])


def _terms(raw: bytes) -> Iterator[float]:
    for byte in raw:
        yield (byte & 15) / 7.5 - 1
        yield (byte >> 4) / 7.5 - 1


def _channel(
    average: float, scale: float, size: tuple[int, int], terms: Iterator[float]
) -> np.ndarray:
    wide, high = size
    at = (np.arange(_GRID) + 0.5) / _GRID * np.pi
    drawn = np.full((_GRID, _GRID), average)
    for y in range(high):
        for x in range(0 if y else 1, wide):
            if x * high < wide * (high - y):
                drawn += 2 * scale * next(terms, 0.0) * np.outer(np.cos(y * at), np.cos(x * at))
    return drawn
