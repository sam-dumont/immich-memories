"""The joins that only two particular shots allow, wherever something finds two such shots.

Finding and drawing are two things. A finder looks at the settled cut and says which shot goes
into which, and what on them makes it possible: the outline of an opening and both
horizons, the edges of what crosses the lens. That is a `FoundJoin`, all in shares of the pictures
themselves; how the film frames them is the render's business (`processing.join_places`).

A finder starts from what preparation stored, captions and facts, and opens only the few pictures
that could stand at a join of this film. It never reads a period's pictures.

A wrong one is worse than none, so a film gets one of each kind at most, far apart, and only
between two shots that cut straight into each other and last long enough.
"""

from __future__ import annotations

import random
from collections.abc import Iterator, Mapping, Sequence
from itertools import pairwise

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.finds import (
    Finder,
    FinderBuilder,
    FoundJoin,
    behind_what_crosses,
    carried_on,
    through_an_opening,
    two_scenes,
)
from immich_memories.analysis.dynamic.opening_finder import goes_through
from immich_memories.analysis.dynamic.pan_finder import pans_on
from immich_memories.analysis.dynamic.shared_joins import CUTS_A_JOIN, cuts_of, may_join
from immich_memories.analysis.dynamic.units import JOIN, Picture, Unit
from immich_memories.analysis.dynamic.unready import is_ready
from immich_memories.analysis.dynamic.walk_finder import walks_on
from immich_memories.processing.drawn_joins import (
    CARRY_ON,
    CROSSING,
    OPENING,
    WHIP,
    join_frames_around,
)
from immich_memories.processing.join_canvas import JOIN_RATE

__all__ = [
    "Finder",
    "FoundJoin",
    "FoundJoins",
    "behind_what_crosses",
    "carried_on",
    "found_joins",
    "through_an_opening",
]

# What looks for each of them; one that isn't ready is not asked.
_FINDERS: Mapping[str, FinderBuilder] = {CARRY_ON: walks_on, OPENING: goes_through, WHIP: pans_on}


class FoundJoins:
    """Puts what the finders found on the film's cuts."""

    extra_pictures: tuple[str, ...] | None = None

    def __init__(self, finders: Sequence[Finder]) -> None:
        self._finders = finders

    def units(self, cut: SettledCut) -> Iterator[Unit]:
        if cut.smart_joins:
            return
        places = {
            (before.asset_id, after.asset_id): index
            for index, (before, after) in enumerate(pairwise(cut.shots))
            # The film opens on its first shot before anything is done to it.
            if index and may_join(cut, before, after)
        }
        cuts = cuts_of(cut)
        found = [join for finder in self._finders for join in finder(cut)]
        used: dict[str, int] = {}
        taken: set[int] = set()
        # Each sort of join is as good as its best one, and gives the one that shows most time.
        best = {join.kind: join.worth for join in sorted(found, key=lambda one: one.worth)}
        for join in sorted(
            found,
            key=lambda one: (-best[one.kind], *(-p for p in one.passed), -one.worth, one.before),
        ):
            index = places.get((join.before, join.after))
            if index is None or join.kind in used or not _lasts(cut, index, join):
                continue
            near = any(abs(cuts[index] - at) < CUTS_A_JOIN for at in used.values())
            if near or {index - 1, index, index + 1} & taken:
                continue
            used[join.kind] = cuts[index]
            taken |= {index, index + 1}
            seed = random.Random(f"{cut.seed}|found|{join.kind}").randrange(2**31)
            yield Unit(
                JOIN,
                (Picture(join.before), Picture(join.after)),
                effect=join.kind,
                options={**join.marks, "seed": seed},
            )


# Which of the two shots are videos. Only a video has something crossing it or somebody walking
# through it, and only a photo stands still to go into.
_MOVING = {
    OPENING: (False, None),
    CROSSING: (True, None),
    CARRY_ON: (True, True),
    WHIP: (True, True),
}


def _lasts(cut: SettledCut, index: int, join: FoundJoin) -> bool:
    """Whether both shots are of the right sort, and show as long as the join plays over them."""
    shots = cut.shots[index : index + 2]
    if join.kind != WHIP and not two_scenes(*shots):
        return False
    if any(
        wanted is not None and shot.moving != wanted
        for shot, wanted in zip(shots, _MOVING[join.kind], strict=True)
    ):
        return False
    needs = join_frames_around(join.kind, JOIN_RATE)
    return all(
        shot.seconds * JOIN_RATE >= frames for shot, frames in zip(shots, needs, strict=True)
    )


def found_joins(film: FilmContext) -> FoundJoins | None:
    asked = [build for effect, build in _FINDERS.items() if is_ready(effect)]
    finders = [finder for build in asked if (finder := build(film)) is not None]
    return FoundJoins(finders) if finders else None
