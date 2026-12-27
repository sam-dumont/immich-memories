"""How the pictures of a group move. Everything starts from rest and comes to rest, and each
picture has a delay, a length and a curve of its own, drawn from the group's seed."""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["FRAME", "Curve", "Move", "between", "curve", "smooth"]

Curve = Callable[[float], float]

# The movements were tuned in frames of a film at 30 a second; everything here is in seconds.
FRAME = 1 / 30


def _clamped(x: float) -> float:
    return min(1.0, max(0.0, x))


def smooth(x: float) -> float:
    return x * x * (3 - 2 * x)


def _firm(x: float) -> float:
    return x * x * x * (x * (6 * x - 15) + 10)


def curve(rng: random.Random, over: float = 0.05) -> Curve:
    """From rest to rest: how sharp, how early it is fastest, and now and then a small settle past
    the end, of `over` at most."""
    sharp = rng.uniform(0, 1)
    early = rng.uniform(0.72, 1.15)
    past = rng.choice((0, 0, 1, 1)) * rng.uniform(0.015, over)

    def way(x: float) -> float:
        x = _clamped(x)
        y = x**early
        there = (1 - sharp) * smooth(y) + sharp * _firm(y)
        return there + past * math.sin(math.pi * x) ** 2 * x

    return way


@dataclass(frozen=True, slots=True)
class Move:
    """A movement between two seconds: 0 before it, 1 after it, or a little past 1 on the way."""

    start: float
    end: float
    way: Curve = smooth

    def at(self, t: float) -> float:
        return self.way(_clamped((t - self.start) / max(1e-6, self.end - self.start)))


def between(a: float, b: float, way: float) -> float:
    return a + (b - a) * way
