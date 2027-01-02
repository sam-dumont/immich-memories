"""Compare the recorded length locally, after collecting courses for this edition."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class CourseMatch:
    """Confidence describes distance agreement, never proof of participation."""

    metres: float
    confidence: Literal["high", "medium", "low"]


def closest_course(metres: float | None, courses: Iterable[float]) -> CourseMatch | None:
    """Rank distinct advertised lengths, withhold confidence near the midpoint of two."""
    if not metres or not math.isfinite(metres) or metres <= 0:
        return None
    ranked = sorted(
        (abs(course - metres), course)
        for course in set(courses)
        if math.isfinite(course) and course > 0
    )
    if not ranked:
        return None
    gap, best = ranked[0]
    # The existing calendar tolerance is 5%. An alternative inside the same
    # margin is not distinguishable from ordinary recording error.
    if len(ranked) > 1 and ranked[1][0] - gap <= best * 0.05:
        return CourseMatch(best, "low")
    if gap <= best * 0.05:
        return CourseMatch(best, "high")
    return CourseMatch(best, "medium" if gap <= best * 0.10 else "low")
