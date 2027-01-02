"""The effects a film has so far, in the order it shows them.

Every maker reads it from the cut (`SettledCut.planned`), and none of them knows the others: what
is here got planned, whoever asked for it and whatever is switched on. A maker that has a choice
asks `repeats`, so the film doesn't show the same effect twice in a row.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from immich_memories.analysis.dynamic.units import AFTER, BEFORE, ENDING, OPENING, Unit

__all__ = ["Offer", "Planned", "PlannedEffects"]

# A unit without a shot of its own stands between two.
_BESIDE: Mapping[str | None, float] = {BEFORE: -0.5, AFTER: 0.5}


@dataclass(frozen=True, slots=True)
class Offer:
    """An effect that works on a shot, and how well next to the others of its kind."""

    unit: Unit
    weight: float


@dataclass(frozen=True, slots=True)
class Planned:
    """One effect: its name, what kind of unit it is, and the places of its first and last shot in
    the cut. A place between two shots ends in a half."""

    effect: str
    kind: str
    first: float
    last: float


@dataclass(frozen=True, slots=True)
class PlannedEffects:
    """The film's effects in its own order. A new one is counted with `adding`."""

    shots: Mapping[str, int] = field(default_factory=dict)
    rows: tuple[Planned, ...] = ()

    @classmethod
    def of(cls, asset_ids: Sequence[str], units: Iterable[Unit]) -> PlannedEffects:
        """What these units put in a cut of these shots."""
        counted = cls({asset_id: place for place, asset_id in enumerate(asset_ids)})
        for unit in units:
            counted = counted.adding(unit)
        return counted

    def adding(self, unit: Unit) -> PlannedEffects:
        """The same with one more unit. One of an unknown shot counts nowhere."""
        row = self._row(unit)
        if row is None:
            return self
        rows = sorted((*self.rows, row), key=lambda one: (one.first, one.last))
        return PlannedEffects(self.shots, tuple(rows))

    def repeats(self, unit: Unit) -> bool:
        """Whether the effect right before or right after this unit would be the same one."""
        row = self._row(unit)
        if row is None:
            return False
        before = [one for one in self.rows if one.first <= row.first]
        after = [one for one in self.rows if one.first > row.first]
        return any(one.effect == row.effect for one in (*before[-1:], *after[:1]))

    def near(self, effect: str | None = None) -> frozenset[str]:
        """The shots an effect works on, and the ones right before and after them.

        Without a name, count every effect planned so far."""
        rows = (
            self.rows if effect is None else tuple(row for row in self.rows if row.effect == effect)
        )
        return frozenset(
            asset_id
            for asset_id, place in self.shots.items()
            if any(row.first - 1 <= place <= row.last + 1 for row in rows)
        )

    def count(self, effect: str) -> int:
        """How often the film has this effect."""
        return sum(row.effect == effect for row in self.rows)

    def where(self, effect: str) -> frozenset[float]:
        """The places in the cut where the film has this effect."""
        return frozenset(row.first for row in self.rows if row.effect == effect)

    def _row(self, unit: Unit) -> Planned | None:
        places = self._places(unit)
        name = unit.effect or unit.kind
        return Planned(name, unit.kind, min(places), max(places)) if places else None

    def _places(self, unit: Unit) -> list[float]:
        if unit.chosen:
            return [self.shots[key] for key in unit.chosen if key in self.shots]
        between = [self.shots[key] for key in unit.beside if key and key in self.shots]
        if between:
            # A map: after the one, or before the other when it stands right after the title.
            return [between[0] + (_BESIDE[AFTER] if unit.beside[0] else _BESIDE[BEFORE])]
        if unit.at == OPENING:
            return [-0.5]
        if unit.at == ENDING:
            return [len(self.shots) - 0.5]
        beside = self.shots.get(unit.anchor or "")
        return [] if beside is None else [beside + _BESIDE.get(unit.at, 0.0)]
