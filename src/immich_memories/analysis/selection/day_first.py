"""The day itself before the days beside it (on this day).

An On This Day film reads each year's day and the one either side of it, because a year often
holds nothing on the date itself. The days beside it are there to fill what the date cannot: a
film titled after one day was cut mostly from its neighbours when they were the busier ones.

So a year's neighbouring pictures wait while its own day still has something to offer. They are
let in for one year when nothing of its own day can be shown, so the year keeps its voice, and
for every year once the days themselves have filled what they can. A year with no picture on
the day never waits.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from typing import Any

from immich_memories.analysis.stories.shortlist import DepictedChoice


class DayFirst:
    """Which offered pictures still wait for their year's own day. Without `on_the_day`, none."""

    def __init__(
        self,
        choices_of: Mapping[str, Sequence[DepictedChoice]] | None = None,
        unit_by_asset: Mapping[str, Any] | None = None,
        *,
        on_the_day: Callable[[str], bool] | None = None,
        era_of: Callable[[str], str | None] | None = None,
    ) -> None:
        self._unit_by_asset = unit_by_asset or {}
        self._beside: dict[str, set[str]] = {}
        self._stories_on_the_day: dict[str, set[str]] = {}
        # Years let in early: each buys the pass that gives the year its voice after all.
        self.released_early = 0
        if on_the_day is None or era_of is None:
            return
        for key, choices in (choices_of or {}).items():
            for asset in (a for c in choices for a in c.members if a in self._unit_by_asset):
                taken = self._taken(asset)
                if (era := era_of(taken)) is None:
                    continue
                if on_the_day(taken):
                    self._stories_on_the_day.setdefault(era, set()).add(key)
                else:
                    self._beside.setdefault(era, set()).add(asset)
        self._beside = {e: a for e, a in self._beside.items() if e in self._stories_on_the_day}

    def _taken(self, asset: str) -> str:
        return self._unit_by_asset[asset][1]["taken"]

    @property
    def active(self) -> bool:
        return bool(self._beside)

    def waits(self, asset: str) -> bool:
        return any(asset in beside for beside in self._beside.values())

    def narrowed(self, choices: Sequence[DepictedChoice]) -> list[DepictedChoice]:
        """The moments on offer now, each holding only the pictures that no longer wait."""
        if not self.active:
            return list(choices)
        offered = []
        for choice in choices:
            members = [a for a in choice.members if not self.waits(a)]
            if len(members) == len(choice.members):
                offered.append(choice)
            elif members:
                offered.append(
                    replace(
                        choice,
                        taken=self._taken(members[0]),
                        primary=members[0],
                        alternatives=members[1:],
                    )
                )
        return offered

    def release_spent(self, unheard: Collection[str]) -> set[str]:
        """Let in the days beside a year when every story of its own day is in `unheard`: stories
        with no shot in the cut and nothing that could become one.

        Returns those stories: with more pictures to offer, they may speak again.
        """
        spent = {e for e in self._beside if self._stories_on_the_day[e] <= set(unheard)}
        for era in spent:
            del self._beside[era]
        self.released_early += len(spent)
        return {key for era in spent for key in self._stories_on_the_day[era]}

    def release(self) -> None:
        """The days themselves have filled what they can: every neighbour may fill the rest."""
        self._beside.clear()
