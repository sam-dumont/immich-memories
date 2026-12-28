"""How the pictures of a group move. Everything starts from rest and comes to rest, and each
picture has a delay, a length and a curve of its own, drawn from the group's seed."""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass

__all__ = ["FRAME", "Curve", "Move", "arrivals", "between", "calm", "curve", "smooth"]

Curve = Callable[[float], float]

# The movements were tuned in frames of a film at 30 a second; everything here is in seconds.
FRAME = 1 / 30


def _clamped(x: float) -> float:
    return min(1.0, max(0.0, x))


def smooth(x: float) -> float:
    return x * x * (3 - 2 * x)


def _firm(x: float) -> float:
    return x * x * x * (x * (6 * x - 15) + 10)


def calm(rng: random.Random) -> Curve:
    """From rest to rest and never back: how sharp, and how early it is fastest."""
    sharp = rng.uniform(0, 1)
    early = rng.uniform(0.72, 1.15)

    def way(x: float) -> float:
        y = _clamped(x) ** early
        return (1 - sharp) * smooth(y) + sharp * _firm(y)

    return way


def curve(rng: random.Random, over: float = 0.05) -> Curve:
    """The same, now and then with a small settle past the end, of about `over` at most."""
    there = calm(rng)
    past = rng.choice((0, 0, 1, 1)) * rng.uniform(0.015, over)

    def way(x: float) -> float:
        x = _clamped(x)
        return there(x) + past * math.sin(math.pi * x) ** 2 * x

    return way


@dataclass(frozen=True, slots=True)
class Move:
    """A movement between two seconds: 0 before it, 1 after it, or a little past 1 on the way."""

    start: float
    end: float
    way: Curve = smooth

    def at(self, t: float) -> float:
        return self.way(_clamped((t - self.start) / max(1e-6, self.end - self.start)))


def arrivals(
    rng: random.Random,
    count: int,
    beats: Sequence[float],
    spread: float,
    lengths: tuple[float, float],
    over: float,
) -> list[Move]:
    """This many arrivals shared out over the beats: the first of each beat's lands on it, the
    others a few frames around it, no two alike. `spread` and `lengths` are in frames."""
    moves, last = [], -1
    for number in range(count):
        beat = number * len(beats) // count
        first, last = beat != last, beat
        length = rng.uniform(*lengths) * FRAME
        lands = beats[beat]
        if not first:
            lands += rng.uniform(-0.6 * spread, 1.6 * spread) * FRAME
        before, after = (0.62, 0.38) if first else (0.7, 0.3)
        moves.append(Move(lands - length * before, lands + length * after, curve(rng, over)))
    return moves


def between(a: float, b: float, way: float) -> float:
    return a + (b - a) * way
