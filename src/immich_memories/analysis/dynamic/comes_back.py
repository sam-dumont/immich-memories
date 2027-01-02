"""Revisit one place in quick stills, ending on its last photo in the film."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from operator import itemgetter

from immich_memories.analysis.corpus.moment_grouping import MOMENT_RADIUS_METRES, metres_between
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.day_run import day_run, days_in_order
from immich_memories.analysis.dynamic.group_choice import Layout
from immich_memories.analysis.dynamic.many_pictures import starts
from immich_memories.analysis.dynamic.rules import opens_on
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.analysis.structure.group_material import ExtraPicture, FilmPhoto

_MIN_VISITS = 4
_MAX_VISITS = 6


@dataclass(frozen=True, slots=True)
class ComesBack:
    """Look for the same people at the same spot, including a spot with nobody on it."""

    layout: Layout
    period_days: int
    extra_pictures: tuple[str, ...] = ()

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        """Pick one place by days visited, then by starred pictures."""
        at, late = starts(cut), cut.seconds * 2 / 3
        choices = []
        for photo in cut.material.photos:
            place = cut.shots[photo.position].place
            if place is None or at[photo.position] < late or not self.layout.shows(photo.shape):
                continue
            if choice := self._visits(cut, photo, place):
                choices.append(choice)
        if choices:
            yield max(choices, key=itemgetter(0))[1]

    def _visits(
        self, cut: SettledCut, photo: FilmPhoto, place: tuple[float, float]
    ) -> tuple[tuple[int, int], Unit] | None:
        def nearby(point: tuple[float, float] | None) -> bool:
            return point is not None and metres_between(place, point) <= MOMENT_RADIUS_METRES

        shots = [
            shot for shot in cut.shots if (not shot.moving or shot.can_stand) and nearby(shot.place)
        ]
        if not shots or shots[-1].asset_id != photo.asset_id:
            return None
        extras = [row for row in cut.material.extras if nearby(row.place)]
        # A place seen too often is probably home, whoever happened to be there.
        days = {shot.own_date.date() for shot in shots if shot.own_date}
        days.update(row.taken.date() for row in extras)
        if len(days) * 3 >= self.period_days:
            return None
        return self._group(cut, photo, shots, extras)

    def _group(
        self,
        cut: SettledCut,
        photo: FilmPhoto,
        shots: Sequence[CutShot],
        extras: Sequence[ExtraPicture],
    ) -> tuple[tuple[int, int], Unit] | None:
        people = cut.material.people
        same = people.get(photo.asset_id, ())
        # Other shots count towards the choice, but stay where the cut put them.
        visits = [shot for shot in shots if people.get(shot.asset_id, ()) == same]
        dates = {shot.own_date.date() for shot in visits if shot.own_date}
        stars = sum(shot.favourite for shot in visits)
        first = opens_on(cut.shots[0])
        best: dict[date, ExtraPicture] = {}
        for extra in extras:
            if people.get(extra.asset_id, ()) != same:
                continue
            day = extra.taken.date()
            dates.add(day)
            stars += extra.starred
            if (
                first <= extra.taken.replace(tzinfo=None)
                and day < photo.taken.date()
                and self.layout.shows(extra.shape)
            ):
                best.setdefault(day, extra)
        if len(best) + 1 < _MIN_VISITS:
            return None
        # The extras come starred and best first. Put the days back in order for the screen.
        chosen = list(best)[: _MAX_VISITS - 1]
        return (len(dates), stars), days_in_order(cut.seed, photo, best, chosen)


def comes_back(film: FilmContext) -> ComesBack | None:
    """The same screens and effect level as a run of days."""
    run = day_run(film)
    return ComesBack(run.layout, sum(span.days for span in film.date_ranges)) if run else None
