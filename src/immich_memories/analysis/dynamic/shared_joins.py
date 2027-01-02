"""The few places where a film doesn't cut plainly from one shot to the next.

Most joins of a film are straight cuts on the beat. One in every seven, where two shots allow it,
is one of the film's own joins instead (`processing.drawn_joins`): the camera swings or dives
between two shots when one of them is lively, and a photo opens in a shape of its own
colours or comes in small, where it covers no face. A film that cuts slowly has them further
apart. The kinds that fit the film take turns, and none comes twice in a row while another fits.

How a join looks comes from the film's seed and which one of the film's joins it is, never from
its pictures: another picture in the film leaves the others as they were. Two of a kind never go
the same way.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from itertools import pairwise
from operator import itemgetter
from typing import Any

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.group_looks import another_share
from immich_memories.analysis.dynamic.looks import ShotLook
from immich_memories.analysis.dynamic.units import JOIN, Picture, Unit
from immich_memories.processing.drawn_joins import COLOUR, INSET, PUNCH, WHIP
from immich_memories.processing.group_leans import LEAN
from immich_memories.processing.join_geometry import card_spot, dive_centre, opening_spot

__all__ = ["CUTS_A_JOIN", "SharedJoins", "cuts_of", "may_join", "shared_joins"]

# One of these joins in so many cuts. What feels busy is how often a plain cut is interrupted, so it is
# counted in cuts. The film whose balance was approved has five in about 35.
CUTS_A_JOIN = 7

# The film's frame, 1080 pixels on its short side.
_FRAMES = {"portrait": (1080.0, 1920.0), "landscape": (1920.0, 1080.0), "square": (1080.0, 1080.0)}
# Degrees a dive turns and a swing slants.
_TURN = (1.5, 3.5)
_SLANT = (3.0, 7.0)

_Pair = tuple[ShotLook, ShotLook]


@dataclass(frozen=True, slots=True)
class _Place:
    """A cut between two shots a join may stand on, which cut of the film it is, and the kinds that
    fit there."""

    index: int
    cut: int
    kinds: tuple[str, ...]
    first: ShotLook
    second: ShotLook


class SharedJoins:
    """Makes the film's own joins."""

    extra_pictures: tuple[str, ...] | None = None

    def __init__(self, film: FilmContext) -> None:
        self._frame = _FRAMES.get(film.orientation or "", _FRAMES["square"])

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        if cut.smart_joins:
            return
        places = list(self._places(cut))
        fits = Counter(kind for place in places for kind in place.kinds)
        looks = _Looks(cut.seed)
        used: list[str] = []
        taken: set[int] = set()
        for run in range(0, len(cut.shots), CUTS_A_JOIN):
            # Rather in the middle of its run, so that two joins are seldom close to each other.
            middle = run + (CUTS_A_JOIN - 1) / 2
            best = max(
                (
                    (
                        _worth(
                            cut.seed, place, kind, fits, used, abs(place.cut - middle) / CUTS_A_JOIN
                        ),
                        place.index,
                        kind,
                        place,
                    )
                    for place in places
                    if run <= place.cut < run + CUTS_A_JOIN
                    and not {place.index - 1, place.index, place.index + 1} & taken
                    for kind in place.kinds
                    if len(fits) == 1 or kind not in used[-1:]
                    if self._has_room(place, kind, looks.seed_of(len(used), kind))
                ),
                default=None,
                key=itemgetter(0, 1, 2),
            )
            if best is None:
                continue
            _, index, kind, place = best
            before, after = cut.shots[index], cut.shots[index + 1]
            look = looks.next(kind)
            if kind in _VARIED:
                look |= _VARIED[kind](look, place, self._frame)
            options = look | {
                "picture": round(place.first.aspect, 4),
                "following": round(place.second.aspect, 4),
                "faces": [[round(at, 4) for at in face] for face in place.first.faces or ()],
            }
            yield Unit(
                JOIN,
                (Picture(before.asset_id), Picture(after.asset_id)),
                effect=kind,
                options=options,
            )
            used.append(kind)
            taken |= {index, index + 1}

    def _places(self, cut: SettledCut) -> Iterator[_Place]:
        numbers = cuts_of(cut)
        pans = [numbers[int(at)] for at in cut.planned.where(WHIP)]
        for index, (before, after) in enumerate(pairwise(cut.shots)):
            # The film opens on its first shot before anything is done to it.
            if index == 0 or not may_join(cut, before, after):
                continue
            first, second = cut.look(before.asset_id), cut.look(after.asset_id)
            if first is None or second is None or first.blank or second.blank:
                continue
            kinds = tuple(k for k, fits in _KINDS.items() if fits((before, after), (first, second)))
            if any(abs(numbers[index] - at) < CUTS_A_JOIN for at in pans):
                kinds = tuple(kind for kind in kinds if kind != WHIP)
            if kinds:
                yield _Place(index, numbers[index], kinds, first, second)

    def _has_room(self, place: _Place, kind: str, seed: int) -> bool:
        """A shape needs a spot free of faces to open on, and a small picture one that covers
        none; the other joins fit anywhere."""
        first, faces = place.first, place.first.faces
        if kind == COLOUR:
            following = place.second.aspect
            spot = opening_spot(faces or (), first.aspect, self._frame, seed, 1, following)
            return spot is not None
        return kind != INSET or (
            faces is not None and card_spot(faces, first.aspect, self._frame, seed) is not None
        )


def shared_joins(film: FilmContext) -> SharedJoins:
    return SharedJoins(film)


def cuts_of(cut: SettledCut) -> list[int]:
    """Which cut of the film comes after each shot; those on one screen together share theirs."""
    return [number for number, screen in enumerate(cut.screens()) for _ in screen]


def _worth(
    seed: int, place: _Place, kind: str, fits: Mapping[str, int], used: list[str], away: float
) -> float:
    """The kind that fits the film's fewest places first, then the one it had least of, near the
    middle of its run of cuts; the draw decides between equals."""
    drawn = random.Random(f"{seed}|{place.index}|{kind}").random()
    return 9 / fits[kind] ** 0.35 - 1.6 * used.count(kind) - away + 0.3 * drawn


def may_join(cut: SettledCut, before: CutShot, after: CutShot) -> bool:
    """Two shots on screens of their own with a straight cut between them, and no card."""
    alone = not before.slot and not after.slot and after.card is None
    free = not {before.asset_id, after.asset_id} & cut.taken
    return alone and free and before.overlap_after == 0


def _lively(_shots: tuple[CutShot, CutShot], looks: _Pair) -> bool:
    """Something goes on in one of them."""
    return any(look.lively for look in looks)


def _opens(shots: tuple[CutShot, CutShot], _looks: _Pair) -> bool:
    """The next shot is a photo, to look at while it opens."""
    return not shots[1].moving


def _comes_in_small(shots: tuple[CutShot, CutShot], looks: _Pair) -> bool:
    """The same, over a photo: where a face goes in a video, nobody knows."""
    return _opens(shots, looks) and not shots[0].moving


_KINDS: Mapping[str, Callable[[tuple[CutShot, CutShot], _Pair], bool]] = {
    PUNCH: _lively,
    WHIP: _lively,
    COLOUR: _opens,
    INSET: _comes_in_small,
}


def _varied_dive(
    look: Mapping[str, Any], place: _Place, frame: tuple[float, float]
) -> dict[str, Any]:
    rng = random.Random(look["seed"] + 1)
    shots = [(shot.faces, shot.aspect) for shot in (place.first, place.second)]
    return {
        "centre": dive_centre(rng, shots, frame[0] / frame[1]),
        "turn": round(look["side"] * rng.uniform(*_TURN), 2),
    }


def _varied_swing(
    look: Mapping[str, Any], _place: _Place, _frame: tuple[float, float]
) -> dict[str, Any]:
    rng = random.Random(look["seed"] + 1)
    return {"slant": round(rng.choice((-1, 1)) * rng.uniform(*_SLANT), 2)}


_VARIED: Mapping[str, Callable[[Mapping[str, Any], _Place, tuple[float, float]], dict[str, Any]]]
_VARIED = {PUNCH: _varied_dive, WHIP: _varied_swing}


@dataclass(slots=True)
class _Looks:
    """How each of the film's joins looks: its seed, its side and its lean."""

    seed: int
    _made: int = 0
    _side: dict[str, int] = field(default_factory=dict)
    _shares: list[float] = field(default_factory=list)

    def seed_of(self, number: int, kind: str) -> int:
        return self._draw(number, kind).randrange(2**31)

    def next(self, kind: str) -> dict[str, Any]:
        """The look of the film's next join. Two of a kind never go the same way, and no small
        picture leans as another did."""
        rng = self._draw(self._made, kind)
        look: dict[str, Any] = {"seed": rng.randrange(2**31)}
        self._made += 1
        side = -self._side.get(kind, random.Random(f"{self.seed}|joins|{kind}").choice((-1, 1)))
        self._side[kind] = look["side"] = side
        if kind == INSET:
            look[LEAN] = side * another_share(rng, self._shares)
        return look

    def _draw(self, number: int, kind: str) -> random.Random:
        return random.Random(f"{self.seed}|joins|{number}|{kind}")
