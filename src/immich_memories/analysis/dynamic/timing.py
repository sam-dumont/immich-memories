"""Beats into seconds. A plan is made before the music, so its lengths are counted in beats."""

from __future__ import annotations

import math

__all__ = ["MOST_EXTRA_SHARE", "PLANNED_BEAT_SECONDS", "ROUNDING", "planned_seconds"]

# The beat a plan counts with before the music exists, and the beat of a film with no music,
# or with music that has no clear beat: 100 a minute, the middle of what the app's music has.
PLANNED_BEAT_SECONDS = 0.6

# How much longer than its cut a film may run for all its groups together.
MOST_EXTRA_SHARE = 0.08

ROUNDING = 1e-6


def planned_seconds(beats: float | None, beat_seconds: float) -> float:
    """A length in beats, at the beat the plan was made with."""
    if beats is None or not math.isfinite(beats) or beats <= 0:
        raise ValueError("A group or a run needs a length in beats")
    if not math.isfinite(beat_seconds) or beat_seconds <= 0:
        raise ValueError("The dynamic plan has no beat to count with")
    return beats * beat_seconds
