"""How one effect differs from the last: which way it goes, how much it leans, its own seed.

Everything comes from the film's seed and the effect's place in the film, never from its
pictures: with one picture changed, the other effects stay exactly as they were. Two effects in a
row never lean the same way, whatever their kinds. Two of a kind never move the same way, and lean
opposite ways too unless their neighbours already lean there. No lean comes twice.
"""

from __future__ import annotations

import random

__all__ = ["Looks"]

# The angles tried for each lean: the one least like those already used is taken.
_TRIES = 8


class Looks:
    """The looks of one film's effects, asked for in the film's order."""

    def __init__(self, seed: int) -> None:
        self._seed = seed
        self._last_lean = random.Random(f"{seed}|lean").choice((-1, 1))
        self._ways: dict[str, int] = {}
        self._leans: dict[str, int] = {}
        # Whether the effect right before the next one leans.
        self._leaning = False
        self._angles: list[float] = []

    def look(self, kind: str, place: int, lean: tuple[float, float] | None = None) -> dict:
        """The effect of this kind at this place of the film: `seed` and `way` (1 or -1), and
        `tilt` in degrees for one that leans, between these two."""
        rng = random.Random(f"{self._seed}|{place}|{kind}")
        look: dict[str, float] = {"seed": rng.randrange(2**31)}
        first = rng.choice((-1, 1))
        self._ways[kind] = -self._ways[kind] if kind in self._ways else first
        look["way"] = self._ways[kind]
        if lean is not None:
            before = self._last_lean if self._leaning else self._leans.get(kind, self._last_lean)
            side = -before
            self._leans[kind] = self._last_lean = side
            angles = [rng.uniform(*lean) for _ in range(_TRIES)]
            angle = max(
                angles, key=lambda one: min((abs(one - used) for used in self._angles), default=0)
            )
            self._angles.append(angle)
            look["tilt"] = round(side * angle, 2)
        self._leaning = lean is not None
        return look
