"""The curves the film's own joins move on: everything starts from rest and comes to rest."""

from __future__ import annotations

import math
import random
from collections.abc import Callable

__all__ = ["Curve", "Move", "between", "eased_both", "seeded_curve", "share_of", "smooth", "varied"]

Curve = Callable[[float], float]


def share_of(at: float, start: float, end: float) -> float:
    """How far `at` is from `start` to `end`, from 0 to 1."""
    return min(1.0, max(0.0, (at - start) / (end - start)))


def between(start: float, end: float, share: float) -> float:
    return start + (end - start) * share


def smooth(share: float) -> float:
    return share * share * (3 - 2 * share)


def varied(seed: int | None) -> Callable[[float], float]:
    """Draws one after the other from a seed, each up to so much either way; none without one."""
    if seed is None:
        return lambda _by: 0.0
    rng = random.Random(seed)
    return lambda by: rng.uniform(-by, by)


def eased_both(share: float) -> float:
    return 4 * share**3 if share < 0.5 else 1 - (2 - 2 * share) ** 3 / 2


def seeded_curve(rng: random.Random, over: float) -> Curve:
    """A curve with rest at both ends: how sharp it is, how early it is fastest, and now and
    then a small settle past the end, are the seed's."""
    sharp, early = rng.uniform(0, 1), rng.uniform(0.72, 1.15)
    settle = rng.choice((0, 0, 1, 1)) * rng.uniform(0.015, over)

    def curve(share: float) -> float:
        share = min(1.0, max(0.0, share))
        x = share**early if share > 0 else 0.0
        smooth = x * x * (3 - 2 * x)
        smoother = x * x * x * (x * (6 * x - 15) + 10)
        moved = (1 - sharp) * smooth + sharp * smoother
        return moved + settle * math.sin(math.pi * share) ** 2 * share

    return curve


class Move:
    """From rest to rest between two moments."""

    def __init__(self, start: float, end: float, curve: Curve) -> None:
        self.start, self._end, self._curve = start, end, curve

    def __call__(self, at: float) -> float:
        return self._curve(share_of(at, self.start, self._end))
