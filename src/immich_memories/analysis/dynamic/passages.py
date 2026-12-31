"""Passages: stretches of a film about one subject, between stretches that run by date.

A theme (`structure.themes`) names a few shots of the cut that show one subject on different
days. They move together to where the last of them stands, and a group of more pictures of it
stands among them; then the dates go on. The cut with its passages in place is a cut like any
other, whose shots in a passage are dated like the last one: that is where the film is when they
show. So everything else, the other effects and the fit included, needs to know nothing of it.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Collection, Iterator, Sequence
from dataclasses import replace
from datetime import datetime
from functools import partial
from itertools import chain

from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.group_choice import Layout, layouts, shape_of_film
from immich_memories.analysis.dynamic.group_looks import Looks
from immich_memories.analysis.dynamic.group_places import with_places
from immich_memories.analysis.dynamic.many_pictures import (
    APART,
    AROUND,
    SPARES,
    family,
    group_unit,
    starts,
)
from immich_memories.analysis.dynamic.rules import LOOKS_BACK, counts_time
from immich_memories.analysis.dynamic.units import BEFORE, Passage, Picture, Unit, stored_unit
from immich_memories.analysis.structure.group_material import (
    SCENERY,
    ExtraPicture,
    FilmPhoto,
    GroupMaterial,
    Theme,
)
from immich_memories.processing.group_grids import CAROUSEL, CLOUD, MOSAIC, WALL

__all__ = ["PASSAGE_KINDS", "arranged", "group_again", "in_place", "themed_passages"]

logger = logging.getLogger(__name__)

# These show pictures by date and end with the film's photo, or show them all at once: older ones
# around it are no step back in time.
PASSAGE_KINDS = (WALL, MOSAIC, CLOUD, CAROUSEL)


def in_place(order: Sequence[str], passage: Passage) -> list[str] | None:
    """The film's shots with a passage's together where the last of them is, less those the film
    lost; None when they no longer follow each other as the passage has them."""
    here = [key for key in order if key in passage.shots]
    if not here or here != [key for key in passage.shots if key in here]:
        return None
    placed: list[str] = []
    for key in order:
        if key == here[-1]:
            placed += here
        elif key not in here:
            placed.append(key)
    return placed


def arranged(cut: SettledCut, passages: Collection[Passage]) -> SettledCut:
    """The cut with these passages in place. Raises `ValueError` for one that can't be."""
    for passage in passages:
        cut = _with_passage(cut, passage)
    return cut.with_its_fades() if passages else cut


def _with_passage(cut: SettledCut, passage: Passage) -> SettledCut:
    order = in_place([shot.asset_id for shot in cut.shots], passage)
    if order is None:
        raise ValueError("A passage has its shots in another order than the film")
    members = [key for key in order if key in passage.shots]
    _check_free(cut, members)
    shots = {shot.asset_id: shot for shot in cut.shots}
    if order == list(shots):
        cards = {key: shot.card for key, shot in shots.items() if shot.card}
    else:
        cards = _cards(cut.shots, members)
    if any(key in cards for key in members[1:]):
        # After "June", or a map that arrives somewhere, nothing older may show.
        raise ValueError("A passage would stand behind a card")
    there = shots[members[-1]].taken_at
    placed = [replace(shots[key], card=cards.get(key)) for key in order]
    return replace(
        cut,
        shots=tuple(
            replace(s, taken_at=there, moved_from=s.own_date) if s.asset_id in members else s
            for s in placed
        ),
        passages=(*cut.passages, passage),
    )


def _check_free(cut: SettledCut, members: Sequence[str]) -> None:
    """Whether these shots may leave their places for the one of the last of them."""
    if any(key in other.shots for key in members for other in cut.passages):
        raise ValueError("A passage takes a shot from another one")
    if cut.material.faces and cut.material.faces.last in members:
        raise ValueError("A passage takes the shot the run of faces ends on")
    at = {shot.asset_id: n for n, shot in enumerate(cut.shots)}
    if any(cut.shots[at[key]].slot for key in members):
        raise ValueError("A passage takes a shot from a shared screen")
    passed = cut.shots[at[members[0]] + 1 : at[members[-1]]]
    if any(shot.card and not counts_time(shot.card) for shot in passed):
        # Where a map or a place card arrived, the film stays until the next one.
        raise ValueError("A passage would go back to a place the film has left")


def _cards(shots: Sequence[CutShot], members: Sequence[str]) -> dict[str, str]:
    """The film's cards by the shot each stands before, once these stand together."""
    cards: dict[str, str] = {}
    waiting = None
    for shot in shots:
        if waiting and shot.card:
            raise ValueError("A passage would leave a card without pictures")
        waiting = shot.card or waiting
        if waiting and shot.asset_id not in members[:-1]:
            if shot.asset_id == members[-1]:
                raise ValueError("A passage would stand behind a card")
            cards[shot.asset_id] = waiting
            waiting = None
    return cards


def themed_passages(
    cut: SettledCut,
    orientation: str | None,
    kinds: Sequence[str] = PASSAGE_KINDS,
    kept: Sequence[Unit] = (),
) -> tuple[tuple[Passage, ...], tuple[Unit, ...]]:
    """The passages this film has time for beside the units it already has (`kept`), each with its
    group of one of these kinds. Its seed says which theme comes first: the stronger one is, the
    more often."""
    frame = shape_of_film(orientation)
    if frame is None:
        return (), ()
    kinds = list(kinds)
    dice = random.Random(f"{cut.seed}|passages")
    dice.shuffle(kinds)
    themes = sorted(
        cut.material.themes, key=lambda one: dice.random() ** (1 / one.strength), reverse=True
    )
    passages, units, stand = _placed(cut, themes, frame, kinds, kept)
    # Of those the film has room for, the one with pictures for the fewest kinds of group chooses
    # its kind first.
    choosing = sorted(stand, key=lambda one: len(_ways(kinds, frame, len(one.extras))))
    again = _placed(cut, choosing, frame, kinds, kept)
    return again[:2] if len(again[0]) == len(passages) else (passages, units)


def _placed(
    cut: SettledCut,
    themes: Sequence[Theme],
    frame: str,
    kinds: Sequence[str],
    kept: Sequence[Unit],
) -> tuple[tuple[Passage, ...], tuple[Unit, ...], list[Theme]]:
    """The passages and groups there is room for when the themes choose in this order, and which
    themes those are."""
    film, units, stand = cut, tuple[Unit, ...](), list[Theme]()
    looks, kinds = Looks(cut.seed), list(kinds)
    for number, theme in enumerate(themes):
        for place in _tries(theme):
            if not cut.taken.isdisjoint(place.shots):
                continue
            passage = Passage(place.shots)
            there = _in_order(film, passage)
            if there is None:
                continue
            newer = _after_its_card(film, there, passage, place)
            beside = _beside(there, passage)
            # A kind the group before or after it doesn't have, while there is another one left.
            other = sorted(kinds, key=lambda kind: family(kind) in beside)
            groups = _groups(there, passage, newer, frame, other, looks, number)
            unit = next((one for one in groups if _fits(there, (*kept, *units), one)), None)
            if unit is not None:
                # What another theme shows must not look like a picture of this one.
                left = there.material.without(unit.extra)
                known = replace(passage, kind=unit.effect or "")
                film = replace(there, material=left, passages=(*film.passages, known))
                units = (*units, unit)
                stand.append(theme)
                # The next one looks different while there is another kind left.
                kinds.sort(key=unit.effect.__eq__)
                break
    return film.passages, units, stand


def _in_order(film: SettledCut, passage: Passage) -> SettledCut | None:
    """The film with this passage, where its shots follow each other already and it is far enough
    from the others. The film keeps its order for no theme."""
    order = [shot.asset_id for shot in film.shots]
    if in_place(order, passage) != order:
        return None
    try:
        there = arranged(film, (passage,))
    except ValueError as error:
        logger.debug("A theme can't stand here: %s", error)
        return None
    return there if _apart(there) else None


def _beside(cut: SettledCut, passage: Passage) -> set[str]:
    """What the groups of the passages right before and right after this one are."""
    at = {shot.asset_id: n for n, shot in enumerate(cut.shots)}
    order = sorted(cut.passages, key=lambda one: at[one.shots[-1]])
    here = order.index(passage)
    return {family(one.kind) for one in (*order[max(0, here - 1) : here], *order[here + 1 :][:1])}


def _tries(theme: Theme) -> Iterator[Theme]:
    """Where a theme may stand, the best first: with all its shots at one place or the other, or
    with as many of them as there is room for, and of those the latest."""
    yield from theme.places
    for many in range(max(len(place.shots) for place in theme.places) - 1, 0, -1):
        for place in theme.places:
            for start in range(len(place.shots) - many, -1, -1):
                if many < len(place.shots):
                    yield replace(place, shots=place.shots[start : start + many])


def _after_its_card(film: SettledCut, there: SettledCut, passage: Passage, theme: Theme) -> Theme:
    """The theme without what is older than its first shot where a card announces that one, or
    than the film's arrival in the place it is in."""
    opens = next(n for n, shot in enumerate(there.shots) if shot.asset_id in passage.shots)
    arrivals = [shot for shot in there.shots[:opens] if shot.card and not counts_time(shot.card)]
    begins = there.shots[opens] if there.shots[opens].card else next(reversed(arrivals), None)
    if begins is None:
        return theme
    since = next(shot.taken_at for shot in film.shots if shot.asset_id == begins.asset_id)
    extras = {extra.asset_id: extra for extra in film.material.for_themes}
    newer = (
        key
        for key in theme.extras
        if key in extras and since and extras[key].taken.replace(tzinfo=None) >= since
    )
    return replace(theme, extras=tuple(newer))


def _apart(cut: SettledCut) -> bool:
    """Whether the newest passage is as far from the others as any two groups of a film."""
    at = {shot.asset_id: start for shot, start in zip(cut.shots, starts(cut), strict=False)}
    ends = [at[passage.shots[-1]] for passage in cut.passages]
    return all(abs(ends[-1] - other) >= APART - AROUND for other in ends[:-1])


def _fits(cut: SettledCut, units: Sequence[Unit], unit: Unit) -> bool:
    fitted = fit_units(cut, units, cut.beat_seconds, proposed=(unit,))
    return len(fitted.effects) > len(units)


def _groups(
    cut: SettledCut,
    passage: Passage,
    theme: Theme,
    frame: str,
    kinds: Sequence[str],
    looks: Looks,
    number: int,
) -> Iterator[Unit]:
    """The groups that could show this theme, the best first. The film's own shots keep the screen
    to themselves and the group stands before the last of them. Where the film has no time for
    that, a photo of its own moves in, a starred one last of all."""
    last = passage.shots[-1]
    until = next(shot.taken_at for shot in cut.shots if shot.asset_id == last)
    extras = _until(cut, theme, until)
    if not extras:
        return
    since = min(extra.taken.replace(tzinfo=None) for extra in extras).isoformat()
    photos = {photo.asset_id: photo for photo in cut.material.photos}
    own = sorted(
        (photos[key] for key in passage.shots if key in photos),
        key=lambda photo: (photo.starred, -photo.position),
    )
    for main in (None, *own):
        for _, layout in _ways(kinds, frame, len(extras) + (main is not None)):
            look = looks.look(layout.kind, number, leans=layout.leans)
            unit = with_places(partial(_group, main=main, layout=layout, look=look), extras, cut)
            if unit is not None:
                unit = replace(unit, options={**unit.options, LOOKS_BACK: since})
                yield stored_unit(unit if main else replace(unit, at=BEFORE, anchor=last))


def _until(cut: SettledCut, theme: Theme, until: datetime | None) -> list[ExtraPicture]:
    """The theme's extra pictures of the stories its shots tell, from after the shot before them
    and before the one it ends on, with one of scenery."""
    if until is None:
        return []
    ties = cut.material.ties
    told = {tie for key in theme.shots for tie in ties.get(key, ())}
    since = _since(cut, theme)
    known = {extra.asset_id: extra for extra in cut.material.for_themes}
    extras = [
        known[key]
        for key in theme.extras
        if key in known
        and since <= known[key].taken.replace(tzinfo=None) <= until
        and told.intersection(ties.get(key, ()))
    ]
    empty = [extra for extra in extras if extra.who == SCENERY][1:]
    return [extra for extra in extras if extra not in empty]


def _since(cut: SettledCut, theme: Theme) -> datetime:
    """When the shot before this theme was taken: a film that runs by date shows nothing older."""
    opens = next(n for n, shot in enumerate(cut.shots) if shot.asset_id in theme.shots)
    before = cut.shots[opens - 1].own_date if opens and not cut.material.one_event else None
    return before or datetime.min


def _ways(kinds: Sequence[str], frame: str, room: int) -> list[tuple[int, Layout]]:
    """How many of this many pictures each layout can show: the kinds in this order, and of one
    kind the layouts that show the most first."""
    ways = (
        sorted(
            (
                (count, layout)
                for layout in layouts(kind, frame)
                if (count := next((n for n in layout.counts if n <= room), 0))
            ),
            key=lambda way: -way[0],
        )
        for kind in kinds
    )
    return list(chain.from_iterable(ways))


def group_again(
    unit: Unit, gone: Collection[str], material: GroupMaterial, frame: str, seed: int
) -> Iterator[Unit]:
    """Other groups in the place of one that lost these pictures, of those it has left: its own kind
    first. None for one that took in several of the film's photos: they play by themselves."""
    if unit.effect not in PASSAGE_KINDS or len(unit.chosen) > 1:
        return
    left = {row.asset_id for row in unit.pictures} - set(gone)
    extras = [extra for extra in material.for_themes if extra.asset_id in left]
    main = next((photo for photo in material.photos if photo.asset_id in unit.chosen), None)
    kinds = sorted(PASSAGE_KINDS, key=lambda kind: kind != unit.effect)
    looks = Looks(seed)
    for number, (_, layout) in enumerate(_ways(kinds, frame, len(extras) + len(unit.chosen))):
        made = _group(extras, main, layout, looks.look(layout.kind, number, leans=layout.leans))
        if made is not None:
            since = {key: unit.options[key] for key in (LOOKS_BACK,) if key in unit.options}
            yield stored_unit(
                replace(
                    made,
                    at=unit.at,
                    anchor=unit.anchor,
                    options={**made.options, **since},
                )
            )


def _group(
    extras: Sequence[ExtraPicture], main: FilmPhoto | None, layout: Layout, look: dict
) -> Unit | None:
    """One group in this layout, around a photo of the film or around its latest extra, with as
    many of them as it has places for; None when they are too few."""
    room = len(extras) + (main is not None)
    count = next((n for n in layout.counts if n <= room), None)
    if count is None:
        return None
    shown = _of_shape(extras, layout.wants)
    added = count - (main is not None)
    closes = main or max(shown[:added], key=lambda extra: extra.taken)
    # None of `PASSAGE_KINDS` lays its pictures over the photo, so it needn't be empty.
    if not layout.takes(closes.shape, (), empty=False):
        return None
    photo = (
        Picture(main.asset_id, starred=main.starred)
        if main
        else Picture(closes.asset_id, "extra", taken_at=closes.taken.isoformat())
    )
    beside = [extra for extra in shown[:added] if extra is not closes]
    spare = shown[added : added + SPARES]
    return group_unit(layout.kind, photo, beside, look, spare, layout=layout)


def _of_shape(extras: Sequence[ExtraPicture], shape: str | None) -> list[ExtraPicture]:
    """The same pictures, those of the shape a layout wants first."""
    return sorted(extras, key=lambda extra: shape is not None and extra.shape != shape)
