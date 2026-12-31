"""The circuit that somebody went round: by its point, and by a lap as long as its own."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from immich_memories.route_map.course import Course
from immich_memories.route_map.named_ways import Passed

__all__ = ["circuits_on"]

# Metres between two times past one place, and the share a lap can differ from what is known.
_SAME_PLACE, _AS_LONG = 30.0, 0.05
# Once round is a road. This often past one place is a circuit.
_TIMES = 3


def circuits_on(course: Course, passed: Sequence[Passed]) -> list[Passed]:
    """Those whose lap was ridden more than once, each once."""
    found: dict[str, Passed] = {}
    for each in passed:
        if "circuit" in each.kinds and each.height and _went_round(course, each):
            found.setdefault(each.name, each)
    return list(found.values())


def _went_round(course: Course, circuit: Passed) -> bool:
    x, y = course.at(circuit.along)
    there = np.flatnonzero(np.hypot(course.x - x, course.y - y) <= _SAME_PLACE)
    along = course.along[there]
    came = along[np.append(True, np.diff(along) > 10 * _SAME_PLACE)]
    if len(came) < _TIMES or circuit.height is None:
        return False
    lap = float(np.median(np.diff(came)))
    return abs(lap - circuit.height) <= _AS_LONG * circuit.height
