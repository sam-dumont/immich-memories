"""Beats into seconds, and the lengths no plan may pass. A plan is made before the music, so its
lengths are counted in beats."""

from __future__ import annotations

import math

__all__ = [
    "LEAST_EXTRA_SECONDS",
    "LEAST_MEMBER_SECONDS",
    "LEAST_SHARE",
    "MAPS_SHARE",
    "MOST_EXTRA_SHARE",
    "MOST_EXTRA_WITH_MAP",
    "MOST_SECONDS_FOR_A_MAP",
    "PLANNED_BEAT_SECONDS",
    "ROUNDING",
    "most_about_outing",
    "planned_seconds",
]

# The beat a plan counts with before the music exists, and the beat of a film with no music,
# or with music that has no clear beat: 100 a minute, the middle of what the app's music has.
PLANNED_BEAT_SECONDS = 0.6

# How much longer than its cut a film may run for all its groups together, and the shortest it
# may get when they need less time than their shots had.
MOST_EXTRA_SHARE = 0.08
# And with the map of a route in it, everything together. What goes past the share above is there
# for the maps alone.
MOST_EXTRA_WITH_MAP = 0.16
# What the maps may take of a film at most, unless it runs longer for them (`most_about_outing`).
MAPS_SHARE = 0.25
# That share of a short film is less than a map takes. It may run so many seconds past it, for the
# shortest map of a whole route and no longer one.
MOST_SECONDS_FOR_A_MAP = 3.0
# A film that is about the outing on its map, at a length the app chose: up to half its cut
# longer or this many seconds, whichever is more. A limit: it only gets what its units need.
_MOST_EXTRA_ABOUT_OUTING = 0.5
_SECONDS_ABOUT_OUTING = 60.0
LEAST_SHARE = 0.95

# What a unit needs at the very least for each picture it shows: one the film chose keeps a beat
# to be seen, an extra one may go by as fast as in a burst.
LEAST_MEMBER_SECONDS = PLANNED_BEAT_SECONDS
LEAST_EXTRA_SECONDS = 0.1

ROUNDING = 1e-6


def planned_seconds(beats: float | None, beat_seconds: float) -> float:
    """A length in beats, at the beat the plan was made with."""
    if beats is None or not math.isfinite(beats) or beats <= 0:
        raise ValueError("A group or a run needs a length in beats")
    if not math.isfinite(beat_seconds) or beat_seconds <= 0:
        raise ValueError("The dynamic plan has no beat to count with")
    return beats * beat_seconds


def most_about_outing(cut_seconds: float) -> float:
    """The seconds a film about its outing may run past its cut."""
    return max(cut_seconds * _MOST_EXTRA_ABOUT_OUTING, _SECONDS_ABOUT_OUTING)
