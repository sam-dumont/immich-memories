"""How clearly a picture shows the people in it: one measure, for choosing between two shots.

A shot of a moment is worth most when it shows somebody the library knows, large, sharp and
whole. Each of those counts for part of every face, so none of them decides alone: a sharp face
beats a larger one that is blurred, and a face against the frame's edge counts for less.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from typing import NamedTuple

from immich_memories.analysis.facts.subject_framing import FaceBox

# Seconds apart, the same face reads up to a fifth clearer or less clear on real libraries.
_CLEARLY = 1.2

# What is left of a face whose box touches the frame's edge: it is most likely cut there.
_AT_THE_EDGE = 0.5


class FaceView(NamedTuple):
    """How clearly a picture shows the known people in it, and its clearest face, whoever it is."""

    known: float = 0.0
    anyone: float = 0.0
    largest_area: float = 0.0


def no_faces(_key: str) -> FaceView:
    return FaceView()


def clearness(box: FaceBox, sharp: float) -> float:
    """How clearly one face shows, from 0 to 1; ``sharp`` is how sharp it is, from 0 to 1.

    The size counts by its square root, so two people beat one of them twice as large.
    """
    width, height = box.x2 - box.x1, box.y2 - box.y1
    if width <= 0 or height <= 0:
        return 0.0
    air = min(box.x1 / width, (1 - box.x2) / width, box.y1 / height, (1 - box.y2) / height)
    whole = _AT_THE_EDGE + (1 - _AT_THE_EDGE) * min(1.0, 2 * max(0.0, air))
    return math.sqrt(math.sqrt(box.size)) * whole * sharp


def face_view(
    faces: Sequence[FaceBox], sharp: Sequence[float], subjects: Collection[str] | None = None
) -> FaceView:
    """The known people of a picture together, and its clearest face whoever it is.

    ``subjects`` are the people the film is about; None counts everybody with a name.
    """
    clear = [(box, clearness(box, s)) for box, s in zip(faces, sharp, strict=True)]
    known: dict[str, float] = {}
    for at, (box, value) in enumerate(clear):
        who = box.person_id or f"face {at}"
        if who in subjects if subjects is not None else box.named:
            known[who] = max(known.get(who, 0.0), value)
    return FaceView(
        sum(known.values()),
        max((value for _box, value in clear), default=0.0),
        max((box.area for box in faces), default=0.0),
    )


def among(views: Sequence[FaceView]) -> list[float]:
    """How these pictures of one moment compare: by the people known, where one of them shows
    any, else by anybody. Those hardly less clear than the clearest are as good as it."""
    known = any(view.known for view in views)
    clear = [view.known if known else view.anyone for view in views]
    best = max(clear, default=0.0)
    return [best if value * _CLEARLY >= best else value for value in clear]
