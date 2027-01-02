"""Quick stills from four other days, ending on a photo near the middle of the film."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.group_choice import Layout, layouts, shape_of_film
from immich_memories.analysis.dynamic.group_looks import Looks
from immich_memories.analysis.dynamic.group_times import COMES, OPENS, SHOWN, group_times
from immich_memories.analysis.dynamic.many_pictures import many_pictures, starts
from immich_memories.analysis.dynamic.rules import TIME_PASSES
from immich_memories.analysis.dynamic.units import GROUP, Need, Picture, Unit
from immich_memories.analysis.structure.group_material import ExtraPicture, FilmPhoto
from immich_memories.processing.group_grids import STILLS

_MIN_DAYS = 14
_OTHER_DAYS = 4


@dataclass(frozen=True, slots=True)
class DayRun:
    """Offer one series of days where the film has a photo to end it on."""

    layout: Layout
    extra_pictures: tuple[str, ...] = ()

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        """Prefer days the film missed. The extras already come best first."""
        shown = {shot.own_date.date() for shot in cut.shots if shot.own_date}
        if not shown or (max(shown) - min(shown)).days + 1 < _MIN_DAYS:
            return
        at, middle = starts(cut), cut.seconds / 2
        photos = [p for p in cut.material.photos if self.layout.shows(p.shape)]
        if not photos:
            return
        photo = min(photos, key=lambda p: abs(at[p.position] - middle))
        first, last = min(shown), photo.taken.date()
        best: dict[date, ExtraPicture] = {}
        for extra in cut.material.extras:
            day = extra.taken.date()
            if (
                extra.after <= photo.position
                and first <= day < last
                and self.layout.shows(extra.shape)
            ):
                best.setdefault(day, extra)
        if len(best) >= _OTHER_DAYS:
            days = sorted(best, key=shown.__contains__)[:_OTHER_DAYS]
            yield days_in_order(cut.seed, photo, best, days)


def days_in_order(
    seed: int, photo: FilmPhoto, best: Mapping[date, ExtraPicture], days: Sequence[date]
) -> Unit:
    """Play the earlier days in turn, then hold on the photo the film chose."""
    return quick_stills(seed, photo, [best[day] for day in days])


def quick_stills(seed: int, photo: FilmPhoto, extras: Sequence[ExtraPicture]) -> Unit:
    """Keep the film's local day order, even when two pictures were taken in different zones."""
    ordered = sorted(extras, key=lambda row: (row.taken.date(), row.taken, row.asset_id))
    return _unit(seed, photo, ordered)


def _unit(seed: int, photo: FilmPhoto, extras: list[ExtraPicture]) -> Unit:
    count = len(extras) + 1
    times = group_times(STILLS, count)
    # Quick stills open on the picture marked SHOWN. Here the film's own photo comes last.
    pictures = [
        Picture(
            row.asset_id,
            "extra",
            at,
            row.taken.isoformat(),
            options={SHOWN: OPENS} if n == 0 else {},
        )
        for n, (row, at) in enumerate(zip(extras, (0.0, *times.comes[:-1]), strict=True))
    ]
    pictures.append(
        Picture(
            photo.asset_id,
            enters=times.comes[-1],
            taken_at=photo.taken.isoformat(),
            starred=photo.starred,
        )
    )
    return Unit(
        GROUP,
        tuple(pictures),
        STILLS,
        needs=(Need(count, times.least, times.comfortable),),
        options=Looks(seed).look(STILLS, photo.position) | {TIME_PASSES: True, COMES: times.comes},
    )


def day_run(film: FilmContext) -> DayRun | None:
    """The maker for films that can show quick stills."""
    frame = shape_of_film(film.orientation)
    if not frame or not film.may_have(STILLS) or not many_pictures(film):
        return None
    return next((DayRun(layout) for layout in layouts(STILLS, frame)), None)
