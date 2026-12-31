"""What the film tests of joins share: films full of them, and how one is looked at."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from immich_memories.analysis.dynamic.units import JOIN, Unit
from immich_memories.processing.drawn_joins import PUNCH, WHIP
from tests.integration.features.film_slice import COLOURS, FilmSlice, colour_share, mark_share

_YEAR = ("--memory-type", "year_in_review", "--year", "2025", "--include-photos")
_TRIP = ("--memory-type", "trip", "--year", "2025", "--trip-index", "1", "--include-photos")

_EVERYWHERE = """
from itertools import pairwise

from immich_memories.analysis.dynamic import step
from immich_memories.analysis.dynamic.units import JOIN, Picture, Unit


class Everywhere:
    switch = None
    extra_pictures = None

    def units(self, cut):
        left = ["colour", "inset", "whip", "punch"]
        for place, (before, after) in enumerate(pairwise(cut.shots)):
            if before.slot or after.slot or after.card or before.overlap_after:
                continue
            # Over a video, nobody knows where a face is.
            fits = [kind for kind in left if kind != "inset" or not before.moving]
            if not fits:
                continue
            left.remove(fits[0])
            left.append(fits[0])
            near = {"video" if shot.moving else "photo" for shot in (before, after)}
            if before.card:
                near.add("card")
            around = [*cut.shots[max(0, place - 1) : place], *cut.shots[place + 2 : place + 3]]
            if any(shot.slot for shot in around):
                near.add("pair")
            options = {
                "seed": place, "side": 1, "lean": 0.3, "faces": [], "picture": 16 / 9, "following": 16 / 9,
                "beside": sorted(near),
            }
            pictures = (Picture(before.asset_id), Picture(after.asset_id))
            yield Unit(JOIN, pictures, effect=fits[0], options=options)


step._MAKERS = (lambda _film: Everywhere(),)
"""


_NOWHERE = """
from immich_memories.analysis.dynamic import step

step._MAKERS = ()
"""

# WHY: no picture of the library is a close-up. This face covers over half of every photo.
_CLOSE_UPS = """
from immich_memories.analysis.dynamic.looks import look_of
from immich_memories.analysis.runtime import backend


def _close_up(preview, _faces, caption):
    return look_of(preview, ((0.05, 0.02, 0.95, 0.98),), caption)


backend.look_of = _close_up
"""
# A plan from before the planner asked for a free spot.
_PLANNED_ALL_THE_SAME = """
from immich_memories.analysis.dynamic.shared_joins import SharedJoins

SharedJoins._has_room = lambda *_asked: True
"""

# A dive and a swing turn on the cut itself; the other two let the next picture in before it.
TURNS = {PUNCH, WHIP}


def _together(frame: np.ndarray, before: str, after: str) -> bool:
    """Both pictures are on this frame in their own colours, side by side: a straight cut has no
    such frame, and a fade mixes them."""
    return min(colour_share(frame, before), colour_share(frame, after)) > 0.06


def _looks_drawn(frames: np.ndarray, before: str, after: str, effect: str) -> bool:
    """`frames` are the second before the change and the one after it."""
    turn = len(frames) // 2
    if effect == PUNCH:
        # The mark of the first picture comes at you just before the cut, and a photo's own move
        # is far slower.
        marks = [mark_share(frame) for frame in frames[:turn]]
        return max(marks[-3:]) > 1.5 * float(np.median(marks[:-8])) > 0
    return sum(_together(frame, before, after) for frame in frames) >= (3 if effect == WHIP else 6)


@dataclass(frozen=True, slots=True)
class Seen:
    """One join between two stills whose colours can be told apart, as the film shows it."""

    effect: str
    turns_at: float
    drawn: bool


def _seen(film: FilmSlice, units: Iterable[Unit]) -> list[Seen]:
    """How the film shows these joins, in playback order."""
    seen, at = [], 0.0
    for unit in units:
        before, after = unit.chosen
        colours = COLOURS.get(before), COLOURS.get(after)
        if None in colours or np.abs(np.subtract(*colours)).max() <= 90:
            continue
        # A place card may show two photos of these same colours long before.
        at = max(at, film.begins(before))
        frames = film.around_cut(before, after, later_than=at)
        at = film.changes_at(before, after, later_than=at)
        seen.append(Seen(unit.effect or "", at, _looks_drawn(frames, before, after, unit.effect)))
    return seen


def _assert_every_join_is_drawn(film: FilmSlice) -> set[str]:
    # A film of the app's own choosing may have other units too, and those have their own tests.
    seen = _seen(film, [unit for unit in film.plan.units if unit.kind == JOIN])
    assert seen, film.result.explain()
    assert all(join.drawn for join in seen), seen
    return {join.effect for join in seen}
