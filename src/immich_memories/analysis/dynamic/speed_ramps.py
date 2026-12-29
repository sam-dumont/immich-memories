"""The videos of a film that run up fast and slow down where their action peaks.

Two halves that don't know each other: `ramp_keys` turns any moment of a clip into speeds, and
`SpeedRamps` chooses the moments, from where somebody clearly runs, jumps or comes up to the camera
(`analysis.clips.peak_action`). Whoever finds moments another way uses the first half alone.

The video's own sound fades out under the music while it plays fast or slow.
"""

from __future__ import annotations

import random
from collections.abc import Iterator

from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.planned import Offer
from immich_memories.analysis.dynamic.units import SHOT, Picture, Unit
from immich_memories.processing.speed_ramp import SPEED_RAMP, Key, fitted_keys, ramp_seconds

__all__ = ["SpeedRamps", "ramp_keys"]

_FPS = 30.0

# How fast it runs up to the moment and how slow it goes there, and how far a seed may move both.
_FAST, _SLOW, _VARIES = 2.4, 0.38, 0.08
# Seconds of the clip: the change of speed, the stretch in slow motion, the way back to normal, and
# the run up to the moment, shorter where the clip has no room for all of it.
_TURNS, _LINGERS, _RECOVERS = 0.25, 0.55, 0.25
_SHORTEST_RUN, _RUN = 1.2, 3.2
_JUST_BEFORE = 0.2
# Seconds a shot may lose to its ramp.
_MOST_LOST = 1.0


def ramp_keys(peaks: float, first: float, last: float, seed: int) -> list[Key] | None:
    """The speeds for a moment that peaks at this second of a clip, inside what may be shown of it.

    None when there is no room to run up to it or to come out of it."""
    rng = random.Random(seed)
    fast = _FAST * rng.uniform(1 - _VARIES, 1 + _VARIES)
    slow = _SLOW * rng.uniform(1 - _VARIES, 1 + _VARIES)
    runs = max(first + _JUST_BEFORE, peaks - _RUN)
    after = peaks + _LINGERS + _RECOVERS
    if peaks - runs < _SHORTEST_RUN or after > last:
        return None
    keys = _keys(runs, peaks, fast, slow)
    return [(round(second, 3), round(speed, 3)) for second, speed in keys]


def _keys(runs: float, peaks: float, fast: float, slow: float) -> list[Key]:
    return [
        (runs - _JUST_BEFORE, 1.0),
        (runs, 1.0),
        (runs + _TURNS, fast),
        (peaks - _TURNS, fast),
        (peaks, slow),
        (peaks + _LINGERS, slow),
        (peaks + _LINGERS + _RECOVERS, 1.0),
    ]


class SpeedRamps:
    """Offers every clear action of the cut, the clearest with the most weight."""

    def offers(self, cut: SettledCut) -> Iterator[Offer]:
        # The film neither opens nor ends on one.
        for shot in cut.shots[1:-1]:
            if (offer := self._ramp(cut, shot)) is not None:
                yield offer

    def _ramp(self, cut: SettledCut, shot: CutShot) -> Offer | None:
        if not _may_ramp(cut, shot):
            return None
        seen = cut.action(shot.asset_id)
        if seen is None:
            return None
        part, action = seen
        seed = random.Random(f"{cut.seed}|{shot.asset_id}").getrandbits(32)
        keys = ramp_keys(action.peaks, part.begins, part.ends, seed)
        fits = keys and fitted_keys(keys, shot.seconds, part.begins, part.ends, _FPS)
        if not keys or not fits:
            return None
        options = {"keys": [list(key) for key in keys], "opens": part.begins}
        # Running up fast uses more of the clip than its time in the film.
        seconds = min(shot.seconds, round(ramp_seconds(fits, _FPS), 3))
        if shot.seconds - seconds > _MOST_LOST:
            return None
        picture = (Picture(shot.asset_id),)
        unit = Unit(SHOT, picture, effect=SPEED_RAMP, seconds=seconds, options=options)
        return Offer(unit, action.strength)


def _may_ramp(cut: SettledCut, shot: CutShot) -> bool:
    """A video alone on screen, away from other effects, with a plain cut after it."""
    free = shot.asset_id not in cut.taken | cut.planned.near()
    return shot.moving and not shot.slot and free and not shot.overlap_after
