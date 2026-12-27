"""Where a film shows many pictures at once: a wall or a mosaic around a photo it already has.

A group is built around one photo of the film, which has the screen to itself for a while: a wall
opens on it and draws back, a mosaic ends with it coming forward. The pictures around it are
extra ones the film left out that share its subject: its outing, a person on it or its town, all of
them the same one. They were taken between the shots around it, are never more than there are and
always as many as fill the grid. So a group needs little time of its own: what its photo
had, and a few seconds more.

Nothing here must happen. A film gets about one group every 35 to 45 seconds where it has the
pictures, none where it hasn't, and never two of a kind in a row. When and how they come is drawn
from the film's seed and their place, not from the pictures: with one picture changed, the other
groups stay as they were. Music comes later, so everything is counted in beats.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.group_looks import Looks
from immich_memories.analysis.dynamic.rules import check_dates, check_one_side_of_cards
from immich_memories.analysis.dynamic.units import GROUP, Need, Picture, Unit
from immich_memories.analysis.structure.group_material import SCENERY, ExtraPicture
from immich_memories.processing.group_grids import GRIDS, MOSAIC, WALL
from immich_memories.processing.memory_budget import holds_a_group, memory_budget

__all__ = [
    "CLOSES",
    "KINDS",
    "OPENS",
    "SHOWN",
    "SPARE",
    "ManyPictures",
    "group_unit",
    "many_pictures",
]

logger = logging.getLogger(__name__)

KINDS = (WALL, MOSAIC)

# How the photo of the film is shown in its group (`Picture.options`): full screen before the
# others come, or full screen after them.
SHOWN = "shown"
OPENS = "opens"
CLOSES = "closes"
# An extra picture that is only shown when another one can't be: its faces fit in no place, or its
# file can't be read. Nobody knows before the group is drawn.
SPARE = "spare"
_SPARES = 4

# Seconds of the cut from one group to the next, and before the first. The groups themselves make
# the film a little longer, so they end up 35 to 45 seconds apart.
_APART = 39.0
_GIVE = 1.5
_FIRST = (10.0, 24.0)
# A group stands at most this far from its time, for a better place, and rather close to it.
_AROUND = 12.0
_LATE = 0.12
# The film's last seconds belong to its last shots.
_BEFORE_THE_END = 6.0
# Pictures in a planned group: whole grids, the largest there are pictures for. A smaller one is
# only drawn when pictures are lost on the way.
_COUNTS = {WALL: (20, 16, 12), MOSAIC: (12, 9)}
# Two pictures of a group are taken at least this far apart: closer ones look the same.
_SECONDS_APART = 20.0
# How much a mosaic leans, in degrees.
_LEANS = (6.0, 11.0)

# Beats. A wall draws back between these two, while its pictures settle, and then stands.
_WALL_COMES = (2.0, 3.0, 4.0, 5.0)
_WALL = Need(0, 11.0, 11.0)
# A mosaic's columns land one a beat. Its photo has come forward by `leaves`, and stays.
_MOSAIC_COMES = (1.0, 2.0, 3.0)
_MOSAIC_LEAVES = 10.0
_MOSAIC = Need(0, 10.0, 13.0)
# What a picture loses beside one already picked that was taken this many seconds from it: the
# same walk or table looks the same ten minutes later.
_ALIKE = ((600.0, 1.2), (3600.0, 0.6), (4 * 3600.0, 0.2))
# And for every day between it and the film's own photo of the group.
_A_DAY_AWAY = 0.6


@dataclass(frozen=True, slots=True)
class _Place:
    """Where a group can stand: the film's photo it takes and the extra pictures it may show."""

    start: float
    shot: int
    starred: bool
    upright: bool
    extras: tuple[ExtraPicture, ...]


class ManyPictures:
    """Makes the film's walls and mosaics."""

    switch: str | None = None
    # It has no picture of its own in mind: what the film finds is what it shows.
    extra_pictures: tuple[str, ...] | None = ()

    def __init__(self, orientation: str | None = None) -> None:
        # The layouts are made for an upright screen; others have none yet.
        self._upright = orientation == "portrait"

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        places = _places(cut) if self._upright else []
        times = dict(enumerate(_times(cut)))
        order = list(times)
        random.Random(f"{cut.seed}|order").shuffle(order)
        # A film without time for all of them keeps some from all along it, not the first ones.
        # Which kind each one is then depends on its new neighbours, so they are made again.
        while True:
            groups = self._groups(cut, places, times)
            made = [groups[n] for n in order if n in groups]
            fitted = fit_units(cut, (), cut.beat_seconds, proposed=made)
            stand = {key for row in fitted.effects for key in row.unit.chosen}
            kept = {n: times[n] for n in groups if groups[n].chosen[0] in stand}
            if len(kept) == len(groups):
                return iter(made)
            times = kept

    def _groups(
        self, cut: SettledCut, places: Sequence[_Place], times: dict[int, float]
    ) -> dict[int, Unit]:
        """The groups at these times, each as large as its pictures allow."""
        looks, used = Looks(cut.seed), set[str]()
        kind = random.Random(f"{cut.seed}|kind").choice(KINDS)
        groups: dict[int, Unit] = {}
        taken, last = -1, -_AROUND
        for number, at in times.items():
            rng = random.Random(f"{cut.seed}|{number}")
            free = [p for p in places if p.shot > taken and p.start >= last + _AROUND]
            # The film's first group may be of either kind; after it they take turns.
            kinds = (kind,) if groups else (kind, _other(kind))
            tried = (
                (_around(cut, place, one, number, used, rng, looks), place)
                for until in _reaches(cut, times, number)
                for one in kinds
                for place in _best_places(free, at, until, one, used, rng)
            )
            unit, place = next((row for row in tried if row[0] is not None), (None, None))
            if unit is None or place is None:
                continue
            groups[number] = unit
            used.update(row.asset_id for row in unit.pictures)
            taken, last, kind = place.shot, place.start, _other(unit.effect or kind)
        return groups


def _around(
    cut: SettledCut,
    place: _Place,
    kind: str,
    number: int,
    used: set[str],
    rng: random.Random,
    looks: Looks,
) -> Unit | None:
    """The group of this kind at this place, None when its pictures are too much alike for it."""
    shot = cut.shots[place.shot]
    left = [extra for extra in place.extras if extra.asset_id not in used]
    extras = _picked(left, [shot.taken_at], _COUNTS[kind][0] - 1 + _SPARES, rng)
    count = next((n for n in _COUNTS[kind] if n <= len(extras) + 1), None)
    if count is None:
        return None
    return group_unit(
        kind,
        Picture(shot.asset_id, starred=shot.favourite),
        extras[: count - 1],
        looks.look(kind, number, _LEANS if kind == MOSAIC else None),
        extras[count - 1 : count - 1 + _SPARES],
    )


def _other(kind: str) -> str:
    return next((other for other in KINDS if other != kind), kind)


def _times(cut: SettledCut) -> list[float]:
    """When groups are due, in seconds of the cut."""
    rng = random.Random(f"{cut.seed}|times")
    first = rng.uniform(*_FIRST)
    times: list[float] = []
    while first + _APART * len(times) < cut.seconds - _BEFORE_THE_END:
        times.append(first + _APART * len(times) + rng.uniform(-_GIVE, _GIVE))
    return times


def _reaches(cut: SettledCut, times: dict[int, float], number: int) -> tuple[float, float]:
    """How late a group due at this time may stand: around it, or, where nothing around it has the
    pictures, anywhere before the next one's places, the last one's until the film's last shots."""
    near = times[number] + _AROUND
    later = min((at for n, at in times.items() if n > number), default=None)
    end = cut.seconds - _BEFORE_THE_END if later is None else later - _AROUND
    return near, max(near, end)


def many_pictures(film: FilmContext) -> ManyPictures | None:
    """The maker for this film; None when this machine hasn't the memory to draw a group at the
    film's size. A group lost at the render would leave a song made for a longer film."""
    budget = memory_budget()
    if film.canvas and budget and not holds_a_group(film.canvas, budget.size):
        logger.info("Not enough memory to draw groups of pictures at this size; none is planned")
        return None
    return ManyPictures(film.orientation)


def _places(cut: SettledCut) -> list[_Place]:
    """Every place a group could stand: around each photo with enough pictures for one that have
    the same thing in common with it."""
    photo = {row.position: row for row in cut.material.photos}
    found, at = [], 0.0
    for number, shot in enumerate(cut.shots):
        if number in photo:
            row = photo[number]
            for extras in cut.material.tied_to([row.asset_id], _fitting(cut, (number,))):
                if len(extras) + 1 >= min(min(counts) for counts in _COUNTS.values()):
                    upright = row.shape == "portrait"
                    found.append(_Place(at, number, row.starred, upright, extras))
        at += shot.seconds - shot.overlap_after
    return found


def _fitting(cut: SettledCut, shots: Sequence[int]) -> tuple[ExtraPicture, ...]:
    """The extra pictures taken where the film is during these shots, by the plan's own rule."""
    first, end = shots[0], shots[-1] + 1
    chosen = tuple(Picture(cut.shots[n].asset_id) for n in shots)
    try:
        check_one_side_of_cards(cut, first, end)
    except ValueError:
        return ()

    def fits(extra: ExtraPicture) -> bool:
        # The rule reads dates; the count of shots before it is a quick way past most others.
        if not first - 1 <= extra.after <= end + 1:
            return False
        try:
            check_dates(Unit(GROUP, (*chosen, _shown(extra))), cut, first, end)
        except ValueError:
            return False
        return True

    return tuple(extra for extra in cut.material.extras if fits(extra))


def _shown(extra: ExtraPicture, enters: float | None = None) -> Picture:
    return Picture(extra.asset_id, "extra", enters, extra.taken.isoformat())


def _best_places(
    places: Sequence[_Place],
    at: float,
    until: float,
    kind: str,
    used: set[str],
    rng: random.Random,
) -> list[_Place]:
    """The places for a group of this kind due at this time, the best first, none later than
    `until`."""

    def there(place: _Place) -> int:
        return 1 + sum(extra.asset_id not in used for extra in place.extras)

    def worth(place: _Place) -> tuple[bool, float]:
        # A starred photo keeps the screen to itself while another one can take the group.
        return not place.starred, (
            min(1.0, there(place) / _COUNTS[kind][0])
            - _LATE * abs(place.start - at)
            + rng.uniform(0.0, 0.3)
        )

    # Only an upright photo is large enough on a wall of upright pictures.
    near = [
        place
        for place in places
        if at - _AROUND <= place.start <= until
        and there(place) >= min(_COUNTS[kind])
        and (place.upright or kind != WALL)
    ]
    return sorted(near, key=worth, reverse=True)


def _picked(
    extras: Sequence[ExtraPicture], around: Sequence[datetime | None], most: int, rng: random.Random
) -> list[ExtraPicture]:
    """The pictures to show, the best first: starred ones, then those of the photos' own moment,
    spread over the time there is, no two of nearly the same second and one of empty scenery at
    most."""
    photos = [taken.replace(tzinfo=None) for taken in around if taken is not None]
    # They come with the best first; the draw only decides between about equal ones.
    left = {
        extra: 1.5 * extra.starred
        + 1.0 * (extra.purpose == "moment")
        - 1.0 * place / max(1, len(extras))
        - _A_DAY_AWAY * min((abs((extra.taken.date() - t.date()).days) for t in photos), default=0)
        + rng.uniform(0.0, 0.3)
        for place, extra in enumerate(extras)
    }
    picked: list[ExtraPicture] = []
    _take_from(left, photos)
    while left and len(picked) < most:
        best = max(left, key=lambda extra: left[extra])
        picked.append(best)
        del left[best]
        _take_from(left, [_clock(best)])
        if best.who == SCENERY:
            left = {extra: worth for extra, worth in left.items() if extra.who != SCENERY}
    return picked


def _clock(extra: ExtraPicture) -> datetime:
    return extra.taken.replace(tzinfo=None)


def _take_from(left: dict[ExtraPicture, float], shown: Sequence[datetime]) -> None:
    """Pictures taken close to a shown one are worth less, and those of about its second go."""
    for extra in list(left):
        for other in shown:
            seconds = abs((_clock(extra) - other).total_seconds())
            if seconds < _SECONDS_APART:
                del left[extra]
                break
            left[extra] -= next((less for within, less in _ALIKE if seconds < within), 0.0)


def group_unit(
    kind: str,
    photo: Picture,
    extras: Sequence[ExtraPicture],
    look: dict[str, float],
    spares: Sequence[ExtraPicture] = (),
) -> Unit:
    """The unit around this photo, with when each of its pictures comes in, by the date they
    have. The nearest in time stand nearest to it on a wall."""
    wall = kind == WALL
    comes, need = (_WALL_COMES, _WALL) if wall else (_MOSAIC_COMES, _MOSAIC)
    ordered = sorted(extras, key=lambda extra: extra.taken)
    shown = {SHOWN: OPENS if wall else CLOSES}
    pictures = [
        Picture(
            photo.asset_id,
            enters=0.0 if wall else comes[0],
            starred=photo.starred,
            options=shown,
        ),
        *(_shown(extra, comes[n * len(comes) // len(ordered)]) for n, extra in enumerate(ordered)),
        *(replace(_shown(extra, comes[-1]), options={SPARE: True}) for extra in spares),
    ]
    columns, rows = GRIDS[kind][0]
    return Unit(
        GROUP,
        tuple(pictures),
        effect=kind,
        # As long with fewer: what it takes is the photo's own time and a look at the whole.
        needs=tuple(
            Need(number, need.least, need.comfortable)
            for number in range(len(pictures), columns * rows - 1, -1)
        ),
        leaves=None if wall else _MOSAIC_LEAVES,
        options=look,
    )
