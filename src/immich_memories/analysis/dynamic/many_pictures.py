"""Where a film shows many pictures at once, or in quick turns, around a photo it already has.

A group is built around one photo of the film, which has the screen to itself for a while: a wall
opens on it and draws back, a mosaic ends with it coming forward. The pictures around it are
extra ones the film left out of the story it was chosen for. They were taken between the shots around it, are never more than there are and
always as many as it has places. So a group needs little time of its own: what its photo had, and a
few seconds more. In a film of one event the shots follow each other so closely that few
pictures lie between them: a group there shows some of everything since the group before it. Every
shot of the film stays in it, in its place. Only a run of the film's person (`person_passage`)
stands on its own.

Nothing here must happen. A film gets about one group every 35 to 45 seconds where it has the
pictures, none where it hasn't, and never two of a kind in a row. When, how and as what they come
is drawn from the film's seed and their place, not from the pictures: with one picture changed,
the other groups stay as they were.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import cache
from typing import Any

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.group_choice import FEWEST, Layout, layouts, shape_of_film
from immich_memories.analysis.dynamic.group_looks import Looks
from immich_memories.analysis.dynamic.group_picks import picked
from immich_memories.analysis.dynamic.group_places import SPARE, with_places, without_a_place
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
    wall_clock,
)
from immich_memories.analysis.dynamic.units import GROUP, Need, Picture, Unit
from immich_memories.analysis.structure.group_material import (
    ExtraPicture,
)
from immich_memories.ending_timing import CLOSING_SECONDS
from immich_memories.processing.group_grids import (
    CAROUSEL,
    CLOUD,
    INSET,
    INSET_BURST,
    KINDS,
    LARGE,
    MOSAIC,
    STACK,
    STILLS,
    UPRIGHT,
    WALL,
)
from immich_memories.processing.memory_budget import holds_a_group, memory_budget

__all__ = [
    "APART",
    "AROUND",
    "SPARES",
    "starts",
    "ManyPictures",
    "group_unit",
    "many_pictures",
]

logger = logging.getLogger(__name__)

# Where that is for the kinds that don't open with it.
_SHOWN = {MOSAIC: CLOSES, CAROUSEL: CLOSES, STACK: CLOSES, CLOUD: BOTH}
# How many spare pictures a group has.
SPARES = 4

# Seconds of the cut from one group to the next, and before the first. The groups themselves make
# the film a little longer, so they end up 35 to 45 seconds apart.
APART = 39.0
_GIVE = 1.5
_FIRST = (10.0, 24.0)
# A group stands at most this far from its time, for a better place, and rather close to it.
AROUND = 8.0
_LATE = 0.2
# A film too short for two of them that far apart still gets two from this length on, around
# these shares of it.
_TWO_FROM, _TWO_AT = 60.0, ((0.15, 0.26), (0.58, 0.70))
# A film about one event has maps of its route or a card besides its shots, and more to show.
_TWO_FROM_IN_ONE_EVENT = 50.0
# The shots of a film of one event follow each other closely, with few pictures between two of them.
# A group there looks back to the group before it.
# Such a film has as many groups as it has this many extra pictures, two at least: several small ones
# would leave none for a wall or a mosaic. They stand this far into their share of the film, with
# most of its pictures behind them.
_PICTURES_A_GROUP, _INTO_ITS_SHARE = 12, (0.62, 0.78)
# How often such a film's groups are made anew to get two of them, one a wall or a mosaic.
_WAYS_TRIED = 12
# These show their pictures by date and end with the film's photo, or show them all at once, so
# they may look back. The others go on from their photo: an older picture after it would be a step
# back in time.
_LOOK_BACK = frozenset({WALL, MOSAIC, CLOUD, CAROUSEL, STACK})
# The kinds take turns between two halves, so no two of a kind are ever side by side, whatever
# pictures there are. Those that look alike are in the same half, and each half has one that is
# happy with few pictures.
_HALVES = (
    ((WALL, MOSAIC, LARGE, INSET, INSET_BURST), (CLOUD, CAROUSEL, STACK, STILLS)),
    ((WALL, MOSAIC, CLOUD, STILLS), (CAROUSEL, LARGE, INSET, INSET_BURST)),
    ((WALL, MOSAIC, CAROUSEL, STILLS), (CLOUD, LARGE, INSET, INSET_BURST)),
    ((WALL, MOSAIC, CLOUD, CAROUSEL, STACK), (STILLS, LARGE, INSET, INSET_BURST)),
)
# Kinds that look alike: none follows another of its family either.
_FAMILY = {
    WALL: "grid",
    MOSAIC: "grid",
    INSET: "large",
    INSET_BURST: "large",
    LARGE: "large",
    STILLS: "turns",
}
# What a grid is worth more when all of its pictures have the shape of its places.
_FOR_ITS_CELLS = 1.0


@dataclass(frozen=True, slots=True)
class _Place:
    """Where a group can stand: the film's photo it is made around, and the extra pictures it may
    show."""

    start: float
    shot: int
    starred: bool
    extras: tuple[ExtraPicture, ...]
    # The shape of its own photo.
    shape: str
    # Nobody is on its own photo.
    empty: bool = False

    def left_for(self, layout: Layout, used: Collection[str]) -> list[ExtraPicture]:
        """The extra pictures such a group could still show here."""
        return [e for e in self.extras if e.asset_id not in used and layout.shows(e.shape)]


class ManyPictures:
    """Makes the film's groups."""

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
        times = dict(enumerate(_where_there_is_most(cut, _times(cut), places)))
        if self._has_person_run:
            # As far from the end as from the start: the last shots leave a group little choice.
            within = (_FIRST[0], cut.seconds - _FIRST[0])
            times = times_around_a_run(cut, times, apart=APART, within=within)
        full = self._fitting(cut, places, times, thrifty=False)
        if cut.material.one_event or len(full) == len(times):
            return full
        # A calm cut has less time to borrow from its stills. Before dropping
        # a whole group, try the smaller layouts at their own reading speed.
        # Keep the fuller pictures when both ways fit as many groups.
        compact = self._fitting(cut, places, times, thrifty=True)
        return max(full, compact, key=len)

    def _fitting(
        self,
        cut: SettledCut,
        places: Sequence[_Place],
        times: dict[int, float],
        *,
        thrifty: bool,
    ) -> list[Unit]:
        order = list(times)
        random.Random(f"{cut.seed}|order").shuffle(order)
        # A film without time for all of them keeps some from all along it, not the first ones.
        # Which kind each one is then depends on its new neighbours, so they are made again.
        while True:
            groups = self._groups(cut, places, times, thrifty=thrifty)
            made = [groups[n] for n in order if n in groups]
            fitted = fit_units(cut, (), cut.beat_seconds, proposed=made)
            stand = {row.unit.key for row in fitted.effects}
            kept = {n: times[n] for n in groups if groups[n].key in stand}
            if len(kept) == len(groups):
                break
            if not thrifty and cut.material.one_event:
                # Small groups take less of the film's time.
                thrifty = True
                continue
            times = kept

        # Try the other inset on the same photos. A different draw mustn't cost the
        # film a group, or move the groups that have nothing to do with this moment.
        insets = {row.key for row in made if row.effect == INSET}
        if not insets or not any(
            e.purpose == "moment" and e.beside in insets for e in cut.material.extras
        ):
            return made
        trial = self._groups(cut, places, times, thrifty=thrifty, bursts=True)
        alternate = _choose_insets(made, trial.values())
        if alternate == made:
            return made
        fitted = fit_units(cut, (), cut.beat_seconds, proposed=alternate)
        return made if fitted.left_out else alternate

    def _groups(
        self,
        cut: SettledCut,
        places: Sequence[_Place],
        times: dict[int, float],
        *,
        thrifty: bool,
        bursts: bool = False,
    ) -> dict[int, Unit]:
        """The groups at these times, each as large as its pictures allow."""
        looks = Looks(cut.seed)
        run = None
        if self._has_person_run:
            run = person_passage(cut, cut.material.person_runs, times)
        # Its pictures are its own, also before the film comes to it.
        used = set(run.unit.extra) if run else set[str]()
        turns = _turns(cut.seed, grids_first=cut.material.one_event, bursts=bursts)
        groups: dict[int, Unit] = {}
        taken, last, stood = -1, None, -AROUND
        for number, at in times.items():
            if run and number == run.number:
                groups[number] = run.unit
                taken, last, stood = run.before - 1, run.unit.effect, at + run.late
                continue
            rng = random.Random(f"{cut.seed}|{number}")
            until = run.before if run and number < run.number else len(cut.shots)
            free = _still_free(places, taken, stood + AROUND, until)
            turn = turns[number % 2][number // 2 % len(turns[number % 2])]
            beside = _beside(cut, last, stood, at, times.values())
            kinds = [kind for kind in turn if family(kind) not in beside]
            tried = (
                (
                    _around(cut, place, layout, number, used, looks, thrifty=thrifty),
                    place,
                    layout,
                )
                for latest in _reaches(cut, times, number)
                # A starred photo keeps the screen to itself while another one can take the group.
                for starred in (False, True)
                for kind in kinds
                for place, layout in _best_places(
                    cut,
                    _offered(cut, free, kind, taken),
                    (at, latest),
                    layouts(kind, self._frame or UPRIGHT),
                    used,
                    rng,
                )
                if place.starred is starred
            )
            for unit, place, layout in tried:
                if unit:
                    unit = _in_turn(cut, place, unit, layout, beside)
                    groups[number] = unit
                    used.update(row.asset_id for row in unit.pictures)
                    taken, last, stood = place.shot, unit.effect, place.start
                    break
        return groups


def _choose_insets(groups: list[Unit], trial: Collection[Unit]) -> list[Unit]:
    """Keep the original photo and its time allowance. Both insets cost the same per second."""
    bursts = {row.key: row for row in trial if row.effect == INSET_BURST}
    chosen = []
    for group in groups:
        burst = bursts.get(group.key)
        if (
            group.effect == INSET
            and burst
            and burst.needs[0].comfortable <= group.needs[0].comfortable
        ):
            group = random.Random(group.options["seed"]).choice((group, burst))
        chosen.append(group)
    return chosen


def _in_turn(
    cut: SettledCut, place: _Place, unit: Unit, original: Layout, beside: set[str]
) -> Unit:
    """If only the small pictures show people, give each a turn in the middle where the
    same pictures fit on a carousel in the time the group already has."""
    screen = cut.material.screen
    if screen is None or family(original.kind) != "large" or CAROUSEL in beside:
        return unit
    layout = Layout(CAROUSEL, original.frame)
    count = len(unit.options[COMES]) + 1
    if count not in layout.counts or not layout.takes(place.shape, (), empty=place.empty):
        return unit

    def faces(key: str) -> bool:
        return bool(screen.picture(key, screen.canvas).faces)

    if faces(unit.key) or not any(map(faces, unit.extra[: count - 1])):
        return unit
    offered = {e.asset_id: e for e in place.extras}
    extras = [offered[key] for key in unit.extra]
    turn = group_unit(
        CAROUSEL,
        unit.pictures[0],
        extras[: count - 1],
        dict(unit.options),
        extras[count - 1 :],
        layout=layout,
    )
    if turn.needs[0].comfortable > unit.needs[0].comfortable or without_a_place(turn, cut):
        return unit
    return turn


def _shows_many(groups: Sequence[Unit]) -> tuple[int, bool]:
    return len(groups), any(family(unit.effect or "") == "grid" for unit in groups)


def _stretch(cut: SettledCut) -> dict[str, Any]:
    """What a group of a film about one event says of itself, for the render to go by too."""
    return {LOOKS_BACK: True} if cut.material.one_event else {}


def _offered(cut: SettledCut, places: Sequence[_Place], kind: str, since: int) -> Sequence[_Place]:
    """The places with the extra pictures this kind may show there. In a film of one event those
    are the ones taken after shot `since`, the last of the group before it, or for a kind that
    shows few, after the place's own first neighbour."""
    if kind == INSET_BURST:
        return [
            replace(
                place,
                extras=tuple(
                    e
                    for e in place.extras
                    if e.purpose == "moment" and e.beside == cut.shots[place.shot].asset_id
                ),
            )
            for place in places
        ]
    if not cut.material.one_event:
        return places
    offered = []
    for place in places:
        first = since + 1 if kind in _LOOK_BACK else place.shot
        extras = tuple(extra for extra in place.extras if extra.after >= first)
        offered.append(replace(place, extras=extras))
    return offered


def family(kind: str) -> str:
    return _FAMILY.get(kind, kind)


def _turns(
    seed: int, *, grids_first: bool = False, bursts: bool = False
) -> list[list[tuple[str, ...]]]:
    """For the even and the odd groups, the kinds each in turn would rather be, the first first.
    A film with two or three groups would often have no wall or mosaic: `grids_first` makes one of
    them the first of its half."""
    rng = random.Random(f"{seed}|kind")
    # One turn for both insets keeps the draw of the other kinds the same.
    skip = INSET if bursts else INSET_BURST
    halves = [[kind for kind in half if kind != skip] for half in rng.choice(_HALVES)]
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
    looks: Looks,
    *,
    thrifty: bool,
) -> Unit | None:
    """The group of this kind at this place, None when its pictures are too much alike for it, or
    too few of them have a place there."""
    look = looks.look(layout.kind, number, leans=layout.leans)

    def made(left: Sequence[ExtraPicture]) -> Unit | None:
        return _of_these(cut, place, layout, left, look, thrifty=thrifty)

    return with_places(made, place.left_for(layout, used), cut)


def _of_these(
    cut: SettledCut,
    place: _Place,
    layout: Layout,
    left: Sequence[ExtraPicture],
    look: dict[str, float],
    *,
    thrifty: bool,
) -> Unit | None:
    """The best of these extra pictures around the place's photo, as many as there is time for."""
    shot = cut.shots[place.shot]
    most = layout.counts[0] - 1 + SPARES
    photos = [row for row in cut.material.photos if row.asset_id == shot.asset_id]
    extras = picked(left, photos, most, cut.material, shape=layout.wants)
    counts = [n for n in layout.counts if n <= len(extras) + 1]
    if not counts:
        return None

    def made(count: int) -> Unit:
        added = count - 1
        return group_unit(
            layout.kind,
            Picture(shot.asset_id, starred=shot.favourite),
            extras[:added],
            look | _stretch(cut),
            extras[added : added + SPARES],
            layout=layout,
        )

    # Some last longer the more they show: a short film has time for the smaller ones only.
    ways = [made(count) for count in counts]
    if thrifty:
        ways.reverse()
    return next((unit for unit in ways if _has_time(cut, unit)), ways[0])


def _has_time(cut: SettledCut, unit: Unit) -> bool:
    return bool(fit_units(cut, (), cut.beat_seconds, proposed=(unit,)).effects)


def _still_free(places: Sequence[_Place], after: int, earliest: float, before: int) -> list[_Place]:
    """The places whose shot stands between these two, from this second of the cut on."""
    return [place for place in places if after < place.shot < before and place.start >= earliest]


def _reaches(cut: SettledCut, times: dict[int, float], number: int) -> tuple[float, float]:
    """How late a group due at this time may stand: around it, or, where nothing around it has the
    pictures, anywhere before the next one's places, the last one's until the film's last shots."""
    near = times[number] + AROUND
    later = min((at for n, at in times.items() if n > number), default=None)
    end = cut.seconds - CLOSING_SECONDS if later is None else later - AROUND
    return near, max(near, end)


def starts(cut: SettledCut) -> list[float]:
    """When each shot starts, in seconds of the cut, and when the film ends."""
    times = [0.0]
    for shot in cut.shots:
        times.append(times[-1] + shot.seconds - shot.overlap_after)
    return times


def _beside(
    cut: SettledCut, last: str | None, stood: float, at: float, times: Collection[float]
) -> set[str]:
    """What stands next to the group at this time: the one before it, of kind `last`, or a passage
    since then, and a passage before the next one is due."""
    due = min((time for time in times if time > at), default=cut.seconds)
    starting = dict(zip((shot.asset_id for shot in cut.shots), starts(cut), strict=False))
    groups = sorted((starting[one.shots[-1]], one.kind) for one in cut.passages)
    before = [kind for start, kind in groups if stood < start <= at]
    after = [kind for start, kind in groups if at < start < due]
    return {family(kind) for kind in (*(before or [last or ""])[-1:], *after[:1])}


def _by_date(cut: SettledCut, start: float) -> bool:
    """Whether a group may stand here: a passage about one subject has a group of its own, so
    there is no other near it, nor near a wall that is planned already."""
    at = dict(zip((shot.asset_id for shot in cut.shots), starts(cut), strict=False))
    walls = (key for key, n in cut.planned.shots.items() if n in cut.planned.where(WALL))
    others = (at[key] for key in (*(passage.shots[-1] for passage in cut.passages), *walls))
    return all(abs(start - other) >= APART - AROUND for other in others)


def _times(cut: SettledCut) -> list[float]:
    """When groups are due, in seconds of the cut."""
    return [time for time in _due(cut) if _by_date(cut, time)]


def _where_there_is_most(
    cut: SettledCut, times: list[float], places: Sequence[_Place]
) -> list[float]:
    """The same groups, all of them moved by as much as brings one to the photo with the most
    starred pictures of its story, then the most of any, as far as they stay in the film. A film of one event has one story."""
    if not times or not places or cut.material.one_event:
        return times
    fullest = max(
        places, key=lambda place: (sum(e.starred for e in place.extras), len(place.extras))
    )
    move = min((fullest.start - time for time in times), key=abs)
    earliest, latest = _FIRST[0] - times[0], cut.seconds - CLOSING_SECONDS - times[-1]
    move = min(max(move, min(earliest, 0.0)), max(latest, 0.0))
    return [time + move for time in times]


def _due(cut: SettledCut) -> list[float]:
    rng = random.Random(f"{cut.seed}|times")
    first = rng.uniform(*_FIRST)
    whole = cut.seconds
    times: list[float] = []
    while first + APART * len(times) < whole - CLOSING_SECONDS:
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
    """The maker for this film; None when it may have no kind of group, or this machine hasn't the
    memory to draw one at the film's size. A group lost at the render would leave a song made for a
    longer film."""
    if not any(film.may_have(kind) for kind in KINDS):
        return None
    budget = None if film.worker else memory_budget()
    if film.canvas and budget and not holds_a_group(film.canvas, budget.size):
        logger.info("Not enough memory to draw groups of pictures at this size; none is planned")
        return None
    return ManyPictures(film.orientation)


def _places(cut: SettledCut) -> list[_Place]:
    """Every place a group could stand: around each photo with enough pictures of its story. None
    is near a passage."""
    photo = {row.position: row for row in cut.material.photos}
    found, at = [], 0.0
    for number, shot in enumerate(cut.shots):
        if row := photo.get(number):
            for extras in cut.material.tied_to([shot.asset_id], _fitting(cut, number)):
                if len(extras) + 1 >= FEWEST:
                    found.append(_Place(at, number, row.starred, extras, row.shape, row.empty))
        at += shot.seconds - shot.overlap_after
    return [place for place in found if _by_date(cut, place.start)]


def _fitting(cut: SettledCut, first: int) -> tuple[ExtraPicture, ...]:
    """The extra pictures a group around this shot may show, by the plan's own rule."""
    end = first + 1
    chosen = (Picture(cut.shots[first].asset_id),)
    since = 0 if cut.material.one_event else first - 1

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
    cut: SettledCut,
    places: Sequence[_Place],
    due: tuple[float, float],
    ways: Sequence[Layout],
    used: set[str],
    rng: random.Random,
) -> list[tuple[_Place, Layout]]:
    """The places for a group of this kind due at a time, and which way to show it there: the best
    first, none later than the second of `due`."""
    at, latest = due

    def there(place: _Place, layout: Layout) -> int:
        return 1 + len(place.left_for(layout, used))

    def in_shape(place: _Place, layout: Layout) -> float:
        """The share of its pictures that have the shape of the places."""
        free = [e.shape == layout.wants for e in place.extras if e.asset_id not in used]
        return sum(free) / max(1, len(free))

    @cache
    def faces(shot: int, kind: str) -> bool:
        screen = cut.material.screen
        if screen is None or family(kind) != "large":
            return False
        return bool(screen.picture(cut.shots[shot].asset_id, screen.canvas).faces)

    def worth(choice: tuple[_Place, Layout]) -> tuple[bool, float]:
        place, layout = choice
        return (
            faces(place.shot, layout.kind),
            min(1.0, there(place, layout) / layout.counts[0])
            - _LATE * abs(place.start - at)
            + _FOR_ITS_CELLS * (len(ways) > 1 and in_shape(place, layout))
            + rng.uniform(0.0, 0.3),
        )

    near = [
        (place, layout)
        for place in places
        for layout in ways
        if at - AROUND <= place.start <= latest
        and there(place, layout) >= min(layout.counts)
        and layout.takes(place.shape, (), empty=place.empty, faces=faces(place.shot, layout.kind))
    ]
    return sorted(near, key=worth, reverse=True)


def group_unit(
    kind: str,
    photo: Picture,
    extras: Sequence[ExtraPicture],
    look: dict[str, float],
    spares: Sequence[ExtraPicture] = (),
    *,
    layout: Layout | None = None,
) -> Unit:
    """The unit around this photo, with when each of its pictures comes in, by the date they
    have. The nearest in time stand nearest to it on a wall."""
    ordered = sorted(map(_shown, extras), key=lambda row: wall_clock(row.taken_at) or datetime.min)
    count = len(ordered) + 1
    times = group_times(kind, count)
    layout = layout or Layout(kind)
    shown = _SHOWN.get(kind, OPENS)
    main = replace(photo, enters=times.photo, options={SHOWN: shown})
    entered = [replace(row, enters=at) for row, at in zip(ordered, times.comes, strict=True)]
    pictures = [
        main,
        *entered,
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
