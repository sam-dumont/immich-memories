"""The day itself before the days beside it (on this day).

An On This Day film reads each year's day and the one either side of it, because a year often
holds nothing on the date itself. The days beside it are there to fill what the date cannot.

The film is chosen first as any other, over all the days. Only then does a shot of a day beside
give its place to one of the day itself (`DayFirst.settle`), so the rule decides between days
and never which picture of a day is shown. Narrowing the choice to the day beforehand did: a
story with more stars than shots shows the middle one, and the middle of a shorter list is
another picture.

An unstarred shot of a day beside gives way to any shot of the day. A starred one gives way only
to a starred one, even when the day is then missing from its year: the owner's star comes first.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.stories.shortlist import DepictedChoice

if TYPE_CHECKING:
    from immich_memories.analysis.selection.carriers import CarrierAdmission


class DayFirst:
    """What each year's own day offers, by story. Without `on_the_day`, no year offers any."""

    def __init__(
        self,
        choices_of: Mapping[str, Sequence[DepictedChoice]] | None = None,
        unit_by_asset: Mapping[str, Any] | None = None,
        *,
        on_the_day: Callable[[str], bool] | None = None,
        era_of: Callable[[str], str | None] | None = None,
    ) -> None:
        self._on_the_day = on_the_day
        self._era_of = era_of
        # Year -> story -> the moments of the year's own day, holding that day's pictures alone.
        self._offers: dict[str, dict[str, list[DepictedChoice]]] = {}
        # The shots that gave their place away, for the record.
        self.gave_way: list[str] = []
        if on_the_day is None or era_of is None:
            return
        units = unit_by_asset or {}

        def taken(asset: str) -> str:
            return units[asset][1]["taken"]

        for key, choices in (choices_of or {}).items():
            for choice in choices:
                own = [a for a in choice.members if a in units and on_the_day(taken(a))]
                if not own or (era := era_of(taken(own[0]))) is None:
                    continue
                narrowed = replace(
                    choice, taken=taken(own[0]), primary=own[0], alternatives=own[1:]
                )
                self._offers.setdefault(era, {}).setdefault(key, []).append(narrowed)

    def _gives_way(
        self, era: str, cut: Sequence[Mapping[str, Any]]
    ) -> tuple[Mapping[str, Any], bool] | None:
        """The year's next shot of a day beside to give up its place, and whether only a starred
        shot may take it; None when the year shows its own day alone.

        The unstarred go first, then the weakest standing, then the latest admitted.
        """
        if self._on_the_day is None or self._era_of is None:
            return None
        beside = [
            c
            for c in cut
            if self._era_of(str(c["taken"])) == era and not self._on_the_day(str(c["taken"]))
        ]
        if not beside:
            return None
        shot = min(
            reversed(beside), key=lambda c: (bool(c.get("favourite")), c.get("standing") or 0)
        )
        return shot, bool(shot.get("favourite"))

    def settle(self, cut: CarrierAdmission) -> None:
        """In each year, shots of the days beside give their place to the day itself, one by
        one, while it has a shot to put there."""
        for era, offers in self._offers.items():
            while (turn := self._gives_way(era, cut.carriers)) is not None:
                shot, starred_only = turn
                if not _swap(cut, shot, offers, starred_only=starred_only):
                    break
                self.gave_way.append(shot["asset_id"])


def _swap(
    cut: CarrierAdmission,
    shot: Mapping[str, Any],
    offers: Mapping[str, Sequence[DepictedChoice]],
    *,
    starred_only: bool,
) -> bool:
    with_star = [row for row in _ranked(cut, offers) if not starred_only or row[3]]
    leaving = cut.take_out(shot)
    for index, story, choice, _starred in with_star:
        if cut.put_in(story, choice, index):
            return True
    cut.put_back(leaving)
    return False


def _ranked(
    cut: CarrierAdmission, offers: Mapping[str, Sequence[DepictedChoice]]
) -> list[tuple[int, Mapping[str, Any], DepictedChoice, bool]]:
    """The day's standing moments the cut does not show: starred first, then the stories in
    funding order, each in the order the rules take its moments. No model is asked."""
    shown = {c["depicted_moment"] for c in cut.carriers}
    cut.gate.ensure([a for choices in offers.values() for c in choices for a in c.members])
    rows = [
        (index, story, choice, cut.starred_choice(choice))
        for index, story in enumerate(cut.stories, 1)
        for choice in cut.rules_order(story, _standing(cut, story, offers), 1)
        if choice.key not in shown
    ]
    return sorted(rows, key=lambda row: not row[3])


def _standing(
    cut: CarrierAdmission, story, offers: Mapping[str, Sequence[DepictedChoice]]
) -> list[DepictedChoice]:
    """A story's moments of the day, each led by its star, or by its first picture that stands."""
    standing = []
    for choice in offers.get(story["key"], ()):
        good = [
            a
            for a in choice.members
            if cut.free(a) and cut.gate.stands(a, story["weight"], story["key"])
        ]
        if good:
            # A star, when there is one, is the picture its moment shows.
            lead = [a for a in good if cut.is_starred(a)] or good
            standing.append(replace(choice, primary=lead[0], alternatives=lead[1:]))
    return standing
