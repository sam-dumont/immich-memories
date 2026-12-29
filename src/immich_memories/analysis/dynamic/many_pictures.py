"""Where a film shows many pictures at once, or in quick turns, around a photo it already has.

A group is built around one photo of the film, which has the screen to itself for a while: a wall
opens on it and draws back, a mosaic ends with it coming forward. The pictures around it are
extra ones the film left out that share its subject: its outing, a person on it or its town, all of
them the same one. They were taken between the shots around it, are never more than there are and
always as many as it has places. So a group needs little time of its own: what its photo had, and a
few seconds more. In a film of one event the shots follow each other so closely that few
pictures lie between them: a group there shows some of everything since the group before it, and
takes in two or three photos of the film as well, never a starred one. Only a run of the film's
person (`person_passage`) stands on its own.

Nothing here must happen. A film gets about one group every 35 to 45 seconds where it has the
pictures, none where it hasn't, and never two of a kind in a row. When, how and as what they come
is drawn from the film's seed and their place, not from the pictures: with one picture changed,
the other groups stay as they were.
"""

from __future__ import annotations

import logging
import random
from collections import Counter
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.group_choice import FEWEST, Layout, layouts, shape_of_film
from immich_memories.analysis.dynamic.group_looks import Looks
from immich_memories.analysis.dynamic.group_times import (
    BOTH,
    CLOSES,
    COMES,
    OPENS,
    SHOWN,
    group_times,
)
from immich_memories.analysis.dynamic.person_passage import person_passage, times_around_a_run
from immich_memories.analysis.dynamic.rules import (
    LOOKS_BACK,
    check_dates,
    check_one_side_of_cards,
    wall_clock,
)
from immich_memories.analysis.dynamic.units import GROUP, Need, Picture, Unit
from immich_memories.analysis.structure.group_material import (
    NOBODY,
    SCENERY,
    STRANGERS,
    ExtraPicture,
    FilmPhoto,
)
from immich_memories.processing.group_grids import (
    CAROUSEL,
    CLOUD,
    INSET,
    LARGE,
    MOSAIC,
    STILLS,
    UPRIGHT,
    WALL,
)
from immich_memories.processing.memory_budget import holds_a_group, memory_budget

__all__ = [
    "APART",
    "AROUND",
    "SPARE",
    "SPARES",
    "starts",
    "ManyPictures",
    "group_unit",
    "many_pictures",
]

logger = logging.getLogger(__name__)

# Where that is for the kinds that don't open with it.
_SHOWN = {MOSAIC: CLOSES, CAROUSEL: CLOSES, CLOUD: BOTH}
# An extra picture that is only shown when another one can't be: its faces fit in no place, or its
# file can't be read. Nobody knows before the group is drawn.
SPARE = "spare"
SPARES = 4

# Seconds of the cut from one group to the next, and before the first. The groups themselves make
# the film a little longer, so they end up 35 to 45 seconds apart.
APART = 39.0
_GIVE = 1.5
_FIRST = (10.0, 24.0)
# A group stands at most this far from its time, for a better place, and rather close to it.
AROUND = 8.0
_LATE = 0.2
# The film's last seconds belong to its last shots.
_BEFORE_THE_END = 6.0
# A film too short for two of them that far apart still gets two from this length on, around
# these shares of it.
_TWO_FROM, _TWO_AT = 60.0, ((0.15, 0.26), (0.58, 0.70))
# A film about one event has maps of its route or a card besides its shots, and more to show.
_TWO_FROM_IN_ONE_EVENT = 50.0
# The shots of a film of one event follow each other closely, with few pictures between two of them.
# A group there looks back to the group before it, and takes in up to so many of the film's own
# photos.
_TAKES_IN = 4
# Such a film has as many groups as it has this many extra pictures, two at least: several small ones
# would leave none for a wall or a mosaic. They stand this far into their share of the film, with
# most of its pictures behind them.
_PICTURES_A_GROUP, _INTO_ITS_SHARE = 12, (0.62, 0.78)
# How often such a film's groups are made anew to get two of them, one a wall or a mosaic.
_WAYS_TRIED = 12
# These show their pictures by date and end with the film's photo, or show them all at once, so
# they may look back. The others go on from their photo: an older picture after it would be a step
# back in time.
_LOOK_BACK = frozenset({WALL, MOSAIC, CLOUD, CAROUSEL})
# What a place is worth less for each photo that loses its own time on screen, and more where the
# film has no time for its groups otherwise.
_ONE_MORE_TAKEN, _TIME_NEEDED = 0.08, 0.5
# The kinds take turns between two halves, so no two of a kind are ever side by side, whatever
# pictures there are. Those that look alike are in the same half, and each half has one that is
# happy with few pictures.
_HALVES = (
    ((WALL, MOSAIC, LARGE, INSET), (CLOUD, CAROUSEL, STILLS)),
    ((WALL, MOSAIC, CLOUD, STILLS), (CAROUSEL, LARGE, INSET)),
    ((WALL, MOSAIC, CAROUSEL, STILLS), (CLOUD, LARGE, INSET)),
    ((WALL, MOSAIC, CLOUD, CAROUSEL), (STILLS, LARGE, INSET)),
)
# Kinds that look alike: none follows another of its family either.
_FAMILY = {
    WALL: "grid",
    MOSAIC: "grid",
    INSET: "large",
    LARGE: "large",
    STILLS: "turns",
}
# What a picture is worth more where it has the shape of its place, and a grid as a whole when all
# of its pictures do.
_FOR_ITS_SHAPE, _FOR_ITS_CELLS = 1.0, 1.0
# Two pictures of a group are taken at least this far apart: closer ones look the same.
_SECONDS_APART = 20.0
# In a film of one event people stop and take three pictures in ten seconds, each of something else:
# a group shows two of them at most, and so many of one kind of scene, or a concert would fill it
# with the same stage. Pictures this many seconds apart are from two places.
_AT_ONCE, _OF_ONE_SCENE = 2, 3
_ANOTHER_PLACE = 300.0

# What a picture loses beside one already picked that was taken this many seconds from it: the
# same walk or table looks the same ten minutes later.
_ALIKE = ((600.0, 1.2), (3600.0, 0.6), (4 * 3600.0, 0.2))
# And for every day between it and the film's own photo of the group.
_A_DAY_AWAY = 0.6


@dataclass(frozen=True, slots=True)
class _Place:
    """Where a group can stand: the film's photo it is made around, the others it takes in, and the
    extra pictures it may show."""

    start: float
    shot: int
    starred: bool
    extras: tuple[ExtraPicture, ...]
    # Every shot it takes, in the film's order, `shot` among them.
    shots: tuple[int, ...]
    # The shape of its own photo, and of the others it takes in.
    shape: str
    others: tuple[str, ...] = ()
    # Nobody is on its own photo.
    empty: bool = False

    def left_for(self, layout: Layout, used: Collection[str]) -> list[ExtraPicture]:
        """The extra pictures such a group could still show here."""
        return [e for e in self.extras if e.asset_id not in used and layout.shows(e.shape)]


class ManyPictures:
    """Makes the film's groups."""

    switch: str | None = None
    # It has no picture of its own in mind: what the film finds is what it shows.
    extra_pictures: tuple[str, ...] | None = ()

    def __init__(self, orientation: str | None = None) -> None:
        # Without one, nobody knows which layouts fit the film.
        self._frame = shape_of_film(orientation)
        # One person through time is drawn for upright films only.
        self._has_person_run = self._frame == UPRIGHT

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        if not cut.material.one_event:
            return iter(self._made(cut))
        # A day has few pictures for its groups, so where the first one stands decides what is left
        # for the second. A few ways are tried, always the same ones for a seed.
        best: list[Unit] = []
        for number in range(_WAYS_TRIED):
            seed = random.Random(f"{cut.seed}|way {number}").getrandbits(48) if number else cut.seed
            made = self._made(replace(cut, seed=seed))
            best = max(best, made, key=_shows_many)
            if len(best) > 1 and _shows_many(best)[1]:
                break
        return iter(best)

    def _made(self, cut: SettledCut) -> list[Unit]:
        places = _places(cut) if self._frame else []
        times = dict(enumerate(_times(cut)))
        if self._has_person_run:
            # As far from the end as from the start: the last shots leave a group little choice.
            within = (_FIRST[0], cut.seconds - _FIRST[0])
            times = times_around_a_run(cut, times, apart=APART, within=within)
        order = list(times)
        random.Random(f"{cut.seed}|order").shuffle(order)
        # A film without time for all of them keeps some from all along it, not the first ones.
        # Which kind each one is then depends on its new neighbours, so they are made again.
        thrifty = False
        while True:
            groups = self._groups(cut, places, times, thrifty=thrifty)
            made = [groups[n] for n in order if n in groups]
            fitted = fit_units(cut, (), cut.beat_seconds, proposed=made)
            stand = {row.unit.key for row in fitted.effects}
            kept = {n: times[n] for n in groups if groups[n].key in stand}
            if len(kept) == len(groups):
                return made
            if not thrifty and cut.material.one_event:
                # The photos a group takes in give it their time, and small ones take less of it.
                thrifty = True
                continue
            times = kept

    def _groups(
        self,
        cut: SettledCut,
        places: Sequence[_Place],
        times: dict[int, float],
        *,
        thrifty: bool,
    ) -> dict[int, Unit]:
        """The groups at these times, each as large as its pictures allow."""
        looks = Looks(cut.seed)
        run = None
        if self._has_person_run:
            run = person_passage(cut, cut.material.person_runs, times)
        # Its pictures are its own, also before the film comes to it.
        used = set(run.unit.extra) if run else set[str]()
        turns = _turns(cut.seed, grids_first=cut.material.one_event)
        groups: dict[int, Unit] = {}
        taken, last, stood = -1, "", -AROUND
        for number, at in times.items():
            if run and number == run.number:
                groups[number] = run.unit
                taken, last, stood = run.before - 1, run.unit.effect or "", at + run.late
                continue
            rng = random.Random(f"{cut.seed}|{number}")
            until = run.before if run and number < run.number else len(cut.shots)
            free = _still_free(places, taken, stood + AROUND, until)
            turn = turns[number % 2][number // 2 % len(turns[number % 2])]
            beside = _beside(cut, last, stood, at, times.values())
            kinds = [kind for kind in turn if family(kind) not in beside]
            tried = (
                (
                    _around(cut, place, layout, number, used, rng, looks, thrifty=thrifty),
                    place,
                    kind,
                )
                for latest in _reaches(cut, times, number)
                # A starred photo keeps the screen to itself while another one can take the group.
                for starred in (False, True)
                for kind in kinds
                for place, layout in _best_places(
                    _offered(cut, free, kind, taken),
                    (at, latest),
                    layouts(kind, self._frame or UPRIGHT),
                    used,
                    rng,
                    thrifty=thrifty,
                )
                if place.starred is starred
            )
            for unit, place, kind in tried:
                if unit:
                    groups[number] = unit
                    used.update(row.asset_id for row in unit.pictures)
                    taken, last, stood = place.shots[-1], kind, place.start
                    break
        return groups


def _shows_many(groups: Sequence[Unit]) -> tuple[int, bool]:
    return len(groups), any(family(unit.effect or "") == "grid" for unit in groups)


def _stretch(cut: SettledCut) -> dict[str, Any]:
    """What a group of a film about one event says of itself, for the render to go by too."""
    return {LOOKS_BACK: True} if cut.material.one_event else {}


def _offered(cut: SettledCut, places: Sequence[_Place], kind: str, since: int) -> Sequence[_Place]:
    """The places with the extra pictures this kind may show there. In a film of one event those
    are the ones taken after shot `since`, the last of the group before it, or for a kind that
    shows few, after the place's own first neighbour."""
    if not cut.material.one_event:
        return places
    offered = []
    for place in places:
        first = since + 1 if kind in _LOOK_BACK else place.shots[0]
        extras = tuple(extra for extra in place.extras if extra.after >= first)
        offered.append(replace(place, extras=extras))
    return offered


def family(kind: str) -> str:
    return _FAMILY.get(kind, kind)


def _turns(seed: int, *, grids_first: bool = False) -> list[list[tuple[str, ...]]]:
    """For the even and the odd groups, the kinds each in turn would rather be, the first first.
    A film with two or three groups would often have no wall or mosaic: `grids_first` makes one of
    them the first of its half."""
    rng = random.Random(f"{seed}|kind")
    halves = [list(half) for half in rng.choice(_HALVES)]
    rng.shuffle(halves)
    for half in halves:
        rng.shuffle(half)
        if grids_first:
            half.sort(key=lambda kind: family(kind) != "grid")
    return [[(*half[n:], *half[:n]) for n in range(len(half))] for half in halves]


def _around(
    cut: SettledCut,
    place: _Place,
    layout: Layout,
    number: int,
    used: set[str],
    rng: random.Random,
    looks: Looks,
    *,
    thrifty: bool,
) -> Unit | None:
    """The group of this kind at this place, None when its pictures are too much alike for it."""
    shot, shots = cut.shots[place.shot], [cut.shots[n] for n in place.shots]
    left = place.left_for(layout, used)
    most = layout.counts[0] - len(shots) + SPARES
    if cut.material.one_event:
        beside = {row.asset_id: row for row in cut.material.photos}
        extras = _picked_from_one_event(
            left, [beside[row.asset_id] for row in shots], most, shape=layout.wants
        )
    else:
        extras = _picked(left, [row.taken_at for row in shots], most, rng, shape=layout.wants)
    counts = [n for n in layout.counts if n <= len(extras) + len(shots)]
    if not counts:
        return None
    look = looks.look(layout.kind, number, layout.lean)

    def made(count: int) -> Unit:
        added = count - len(shots)
        return group_unit(
            layout.kind,
            Picture(shot.asset_id, starred=shot.favourite),
            extras[:added],
            look | _stretch(cut),
            extras[added : added + SPARES],
            [Picture(row.asset_id, taken_at=_date_of(row)) for row in shots if row is not shot],
            layout=layout,
        )

    # Some last longer the more they show: a short film has time for the smaller ones only.
    ways = [made(count) for count in counts]
    if thrifty:
        ways.reverse()
    return next((unit for unit in ways if _has_time(cut, unit)), ways[0])


def _has_time(cut: SettledCut, unit: Unit) -> bool:
    return bool(fit_units(cut, (), cut.beat_seconds, proposed=(unit,)).effects)


def _date_of(shot: CutShot) -> str | None:
    return None if shot.taken_at is None else shot.taken_at.isoformat()


def _still_free(places: Sequence[_Place], after: int, earliest: float, before: int) -> list[_Place]:
    """The places whose shots all stand between these two, from this second of the cut on."""
    return [
        place
        for place in places
        if after < place.shots[0] and place.shots[-1] < before and place.start >= earliest
    ]


def _reaches(cut: SettledCut, times: dict[int, float], number: int) -> tuple[float, float]:
    """How late a group due at this time may stand: around it, or, where nothing around it has the
    pictures, anywhere before the next one's places, the last one's until the film's last shots."""
    near = times[number] + AROUND
    later = min((at for n, at in times.items() if n > number), default=None)
    end = cut.seconds - _BEFORE_THE_END if later is None else later - AROUND
    return near, max(near, end)


def starts(cut: SettledCut) -> list[float]:
    """When each shot starts, in seconds of the cut, and when the film ends."""
    times = [0.0]
    for shot in cut.shots:
        times.append(times[-1] + shot.seconds - shot.overlap_after)
    return times


def _beside(
    cut: SettledCut, last: str, stood: float, at: float, times: Collection[float]
) -> set[str]:
    """What stands next to the group at this time: the one before it, of kind `last`, or a passage
    since then, and a passage before the next one is due."""
    due = min((time for time in times if time > at), default=cut.seconds)
    starting = dict(zip((shot.asset_id for shot in cut.shots), starts(cut), strict=False))
    groups = sorted((starting[one.shots[-1]], one.kind) for one in cut.passages)
    before = [kind for start, kind in groups if stood < start <= at]
    after = [kind for start, kind in groups if at < start < due]
    return {family(kind) for kind in (*(before or [last])[-1:], *after[:1])}


def _by_date(cut: SettledCut, start: float) -> bool:
    """Whether a group may stand here: a passage about one subject has a group of its own, so
    there is no other near it."""
    at = dict(zip((shot.asset_id for shot in cut.shots), starts(cut), strict=False))
    passages = (at[passage.shots[-1]] for passage in cut.passages)
    return all(abs(start - other) >= APART - AROUND for other in passages)


def _times(cut: SettledCut) -> list[float]:
    """When groups are due, in seconds of the cut."""
    return [time for time in _due(cut) if _by_date(cut, time)]


def _due(cut: SettledCut) -> list[float]:
    rng = random.Random(f"{cut.seed}|times")
    first = rng.uniform(*_FIRST)
    # How long the film is, not how much of it selection filled with shots.
    whole = cut.seconds + cut.group_seconds
    times: list[float] = []
    while first + APART * len(times) < whole - _BEFORE_THE_END:
        times.append(first + APART * len(times) + rng.uniform(-_GIVE, _GIVE))
    two_from = _TWO_FROM_IN_ONE_EVENT if cut.material.one_event else _TWO_FROM
    if len(times) < 2 and whole >= two_from:
        times = [cut.seconds * rng.uniform(*around) for around in _TWO_AT]
    enough = max(2, len(cut.material.extras) // _PICTURES_A_GROUP)
    if cut.material.one_event and enough <= len(times):
        share = cut.seconds / enough
        return [share * (n + rng.uniform(*_INTO_ITS_SHARE)) for n in range(enough)]
    return times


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
    the same thing in common with it, and in a film of one event around a few photos in a row.
    None is near a passage."""
    photo = {row.position: row for row in cut.material.photos}
    most = _TAKES_IN if cut.material.one_event else 1
    found, at = [], 0.0
    for number, shot in enumerate(cut.shots):
        for shots in _in_a_row(number, photo, most):
            around = _fitting(cut, shots)
            for extras in cut.material.tied_to([photo[n].asset_id for n in shots], around):
                if len(extras) + len(shots) < FEWEST:
                    continue
                # It opens on the first of them or ends on the last.
                for main in {shots[0], shots[-1]}:
                    others = tuple(photo[n].shape for n in shots if n != main)
                    row = photo[main]
                    found.append(
                        _Place(at, main, row.starred, extras, shots, row.shape, others, row.empty)
                    )
        at += shot.seconds - shot.overlap_after
    return [place for place in found if _by_date(cut, place.start)]


def _in_a_row(first: int, photo: Mapping[int, FilmPhoto], most: int) -> Iterator[tuple[int, ...]]:
    """The runs of the film's photos from this one on that may share a group. A starred one is
    never taken in with others: it keeps the screen to itself."""
    if first in photo:
        yield (first,)
    for last in range(first + 1, first + most):
        if any(n not in photo or photo[n].starred for n in range(first, last + 1)):
            return
        yield tuple(range(first, last + 1))


def _fitting(cut: SettledCut, shots: Sequence[int]) -> tuple[ExtraPicture, ...]:
    """The extra pictures a group of these shots may show, by the plan's own rule."""
    first, end = shots[0], shots[-1] + 1
    chosen = tuple(Picture(cut.shots[n].asset_id) for n in shots)
    since = 0 if cut.material.one_event else first - 1
    try:
        check_one_side_of_cards(cut, first, end)
    except ValueError:
        return ()

    def fits(extra: ExtraPicture) -> bool:
        # The rule reads dates; the count of shots before it is a quick way past most others.
        if not since <= extra.after <= end + 1:
            return False
        try:
            check_dates(
                Unit(GROUP, (*chosen, _shown(extra)), options=_stretch(cut)), cut, first, end
            )
        except ValueError:
            return False
        return True

    return tuple(extra for extra in cut.material.extras if fits(extra))


def _shown(extra: ExtraPicture, enters: float | None = None) -> Picture:
    return Picture(extra.asset_id, "extra", enters, extra.taken.isoformat())


def _best_places(
    places: Sequence[_Place],
    due: tuple[float, float],
    ways: Sequence[Layout],
    used: set[str],
    rng: random.Random,
    *,
    thrifty: bool = False,
) -> list[tuple[_Place, Layout]]:
    """The places for a group of this kind due at a time, and which way to show it there: the best
    first, none later than the second of `due`."""
    at, latest = due

    def there(place: _Place, layout: Layout) -> int:
        return len(place.shots) + len(place.left_for(layout, used))

    def in_shape(place: _Place, layout: Layout) -> float:
        """The share of its pictures that have the shape of the places."""
        free = [e.shape == layout.wants for e in place.extras if e.asset_id not in used]
        return sum(free) / max(1, len(free))

    def worth(choice: tuple[_Place, Layout]) -> float:
        place, layout = choice
        return (
            min(1.0, there(place, layout) / layout.counts[0])
            + (_TIME_NEEDED if thrifty else -_ONE_MORE_TAKEN) * (len(place.shots) - 1)
            - _LATE * abs(place.start - at)
            + _FOR_ITS_CELLS * (len(ways) > 1 and in_shape(place, layout))
            + rng.uniform(0.0, 0.3)
        )

    near = [
        (place, layout)
        for place in places
        for layout in ways
        if at - AROUND <= place.start <= latest
        and there(place, layout) >= min(layout.counts)
        and layout.takes(place.shape, place.others, empty=place.empty)
        and len(place.shots) < min(layout.counts)
        and place.shot == place.shots[-1 if _SHOWN.get(layout.kind) == CLOSES else 0]
    ]
    return sorted(near, key=worth, reverse=True)


def _picked(
    extras: Sequence[ExtraPicture],
    around: Sequence[datetime | None],
    most: int,
    rng: random.Random,
    *,
    shape: str | None = None,
) -> list[ExtraPicture]:
    """The pictures to show, the best first: starred ones, then those of the photos' own moment, those
    without anybody after all others. They are spread over the time there is, no two of nearly the
    same second and one of empty scenery at most. Those of this `shape` come first where others
    would show too little."""
    photos = [taken.replace(tzinfo=None) for taken in around if taken is not None]
    # They come with the best first; the draw only decides between about equal ones.
    left = {
        extra: 1.5 * extra.starred
        + 1.0 * (extra.purpose == "moment")
        + _FOR_ITS_SHAPE * (shape is not None and extra.shape == shape)
        - 1.0 * place / max(1, len(extras))
        - _A_DAY_AWAY * min((abs((extra.taken.date() - t.date()).days) for t in photos), default=0)
        + rng.uniform(0.0, 0.3)
        for place, extra in enumerate(extras)
    }
    picked: list[ExtraPicture] = []
    _take_from(left, photos)
    while left and len(picked) < most:
        best = max(left, key=lambda extra: (_somebody_or_starred(extra), left[extra]))
        picked.append(best)
        del left[best]
        _take_from(left, [_clock(best)])
        if best.who == SCENERY:
            left = {extra: worth for extra, worth in left.items() if extra.who != SCENERY}
    return picked


def _somebody_or_starred(extra: ExtraPicture) -> bool:
    return extra.starred or extra.who not in (NOBODY, SCENERY)


def _picked_from_one_event(
    extras: Sequence[ExtraPicture],
    beside: Sequence[FilmPhoto],
    most: int,
    *,
    shape: str | None = None,
) -> list[ExtraPicture]:
    """The pictures to show beside these photos of a film of one event, the best first: spread over
    its places and moments before anything else, then starred ones, those of this `shape` where
    others would show too little, and the better ones. Pictures of only strangers come after all others."""
    place = _places_of([*beside, *extras])
    shown: list[FilmPhoto | ExtraPicture] = list(beside)
    left, picked = list(extras), list[ExtraPicture]()
    while len(picked) < most:
        left = [extra for extra in left if _shows_something_else(extra, shown)]
        if not left:
            break
        seen = Counter(place[row.asset_id] for row in shown)
        order = [
            (
                not _somebody_or_starred(extra),
                extra.who == STRANGERS and not extra.starred,
                seen[place[extra.asset_id]],
                not extra.starred,
                shape is not None and extra.shape != shape,
                -extra.quality,
                extra.taken,
                extra.asset_id,
            )
            for extra in left
        ]
        best = left[order.index(min(order))]
        picked.append(best)
        shown.append(best)
        left.remove(best)
    return picked


def _places_of(pictures: Sequence[FilmPhoto | ExtraPicture]) -> dict[str, tuple[int, str]]:
    """Where each picture was taken, as far as its time tells: minutes later is somewhere else."""
    found: dict[str, tuple[int, str]] = {}
    stop, last = 0, datetime.min
    for row in sorted(pictures, key=_clock):
        stop += (_clock(row) - last).total_seconds() > _ANOTHER_PLACE
        found[row.asset_id], last = (stop, row.moment), _clock(row)
    return found


def _shows_something_else(extra: ExtraPicture, shown: Sequence[FilmPhoto | ExtraPicture]) -> bool:
    """Whether a group with these pictures of one event has room for this one too."""
    scenery = any(isinstance(row, ExtraPicture) and row.who == SCENERY for row in shown)
    if extra.who == SCENERY and scenery:
        return False
    if extra.view and sum(row.view == extra.view for row in shown) >= _OF_ONE_SCENE:
        return False
    times = sorted(map(_clock, (*shown, extra)))
    return all(
        (later - first).total_seconds() >= _SECONDS_APART
        for first, later in zip(times, times[_AT_ONCE:], strict=False)
    )


def _clock(picture: FilmPhoto | ExtraPicture) -> datetime:
    return picture.taken.replace(tzinfo=None)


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
    others: Sequence[Picture] = (),
    *,
    layout: Layout | None = None,
) -> Unit:
    """The unit around this photo, with when each of its pictures comes in, by the date they
    have. The nearest in time stand nearest to it on a wall. `others` are photos of the film that
    move in with it, on the side of it they have in the film."""
    ordered = sorted(
        (*map(_shown, extras), *others), key=lambda row: wall_clock(row.taken_at) or datetime.min
    )
    count = len(ordered) + 1
    times = group_times(kind, count)
    layout = layout or Layout(kind)
    shown = _SHOWN.get(kind, OPENS)
    main = replace(photo, enters=times.photo, options={SHOWN: shown})
    entered = [replace(row, enters=at) for row, at in zip(ordered, times.comes, strict=True)]
    # The film's own photos stay in the film's order.
    around = [*entered, main] if others and shown == CLOSES else [main, *entered]
    pictures = [
        *around,
        *(replace(_shown(extra, times.comes[-1]), options={SPARE: True}) for extra in spares),
    ]
    return Unit(
        GROUP,
        tuple(pictures),
        effect=kind,
        needs=_needs(kind, len(pictures), times.least, times.comfortable, layout.fewest),
        leaves=times.leaves,
        options=look | {COMES: times.comes} | layout.options,
    )


def _needs(
    kind: str, pictures: int, least: float, comfortable: float, fewest: int
) -> tuple[Need, ...]:
    """As long with fewer pictures: what a group takes is a look at the whole."""
    return tuple(Need(number, least, comfortable) for number in range(pictures, fewest - 1, -1))
