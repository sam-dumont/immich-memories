"""Who somebody on a video can be, and whether two videos are one recording: from stored facts.

Seen from behind nobody is recognised. The caption still says whether it is a child or a grown-up,
and the pictures taken around then say who was there. Where that leaves one person, it is them.
In any doubt it is nobody.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Iterable
from datetime import datetime, timedelta

import numpy as np

from immich_memories.api.models import Asset, Person

__all__ = ["one_recording", "who_walks"]

_CHILD = re.compile(r"\b(child|children|toddler|baby|boy|girl|kid|infant)s?\b", re.IGNORECASE)
_GROWN = re.compile(
    r"\b(man|men|woman|women|person|father|mother|couple|performer|adult|cyclist|hiker)\b",
    re.IGNORECASE,
)
# A caption calls somebody younger than this a child.
_CHILD_MONTHS = 13 * 12
# How far around a video a picture says who was there.
_AROUND = timedelta(hours=3)
# Two hashes of one recording differ by next to nothing, two of other scenes by over ten times this.
_ONE_RECORDING = 2.0


def who_walks(video: Asset, caption: str, library: Iterable[Asset]) -> Person | None:
    """The one person this can be: recognised on the video, or else around it."""
    child, grown = _CHILD.search(caption), _GROWN.search(caption)
    if child is grown is None:
        return None
    # Who is named first is who the video is about.
    is_child = child is not None and (grown is None or child.start() < grown.start())
    taken = video.local_taken_at
    recognised = _of_that_age(video.people, taken, is_child)
    if not recognised:
        there = (p for one in library if _near(one, taken) for p in one.people)
        recognised = _of_that_age(there, taken, is_child)
    return next(iter(recognised.values())) if len(recognised) == 1 else None


def _near(picture: Asset, taken: datetime) -> bool:
    return abs(picture.local_taken_at - taken) <= _AROUND


def _of_that_age(people: Iterable[Person], taken: datetime, is_child: bool) -> dict[str, Person]:
    found = {}
    for person in people:
        if (born := person.birth_date) is None:
            continue
        months = (taken.year - born.year) * 12 + taken.month - born.month
        if months >= 0 and (months < _CHILD_MONTHS) == is_child:
            found[person.id] = person
    return found


def one_recording(one: str | None, other: str | None) -> bool:
    """Whether two thumbhashes are of one recording, kept twice. Without both, it may be."""
    first, second = _bytes(one), _bytes(other)
    if not len(first) or not len(second):
        return True
    if len(first) != len(second):
        return False
    return float(np.abs(first - second).mean()) <= _ONE_RECORDING


def _bytes(thumbhash: str | None) -> np.ndarray:
    try:
        raw = base64.b64decode(thumbhash or "", validate=True)
    except (binascii.Error, ValueError):
        raw = b""
    return np.frombuffer(raw, np.uint8).astype(int)
