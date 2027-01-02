"""A swing along the pan both cameras made at the cut."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise

from immich_memories.analysis.clips.shot_actions import ShotPart
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import SettledCut
from immich_memories.analysis.dynamic.finds import Finder, FoundJoin
from immich_memories.analysis.dynamic.shared_joins import may_join
from immich_memories.processing.drawn_joins import WHIP

_SECONDS = 0.5
# Least sideways movement per step, in percent of the picture's width.
_SIDEWAYS = 1.5


def pans_on(film: FilmContext) -> Finder | None:
    """Find a swing only where the film can draw it."""
    return _find if film.may_have(WHIP) else None


def _find(cut: SettledCut) -> Iterator[FoundJoin]:
    if cut.camera_shifts is None:
        return
    # The opening shot never has a join.
    for before, after in pairwise(cut.shots[1:]):
        if not (before.moving and after.moving and may_join(cut, before, after)):
            continue
        one, other = cut.video(before.asset_id), cut.video(after.asset_id)
        if one is None or other is None:
            continue
        end, start = one.window[1], other.window[0]
        if min(end - one.window[0], other.window[1] - start) < _SECONDS:
            continue
        tail = ShotPart(one.asset, end - _SECONDS, end)
        head = ShotPart(other.asset, start, start + _SECONDS)
        side = _pan(cut.camera_shifts(tail))
        if side and side == _pan(cut.camera_shifts(head)):
            yield FoundJoin(WHIP, before.asset_id, after.asset_id, {"side": side, "slant": 0})


def _pan(shifts: list[tuple[float, float]]) -> int:
    if not shifts:
        return 0
    # The view moves right when the camera turns left.
    side = -1 if shifts[0][0] > 0 else 1
    if all(-side * x >= _SIDEWAYS and abs(x) > 2 * abs(y) for x, y in shifts):
        return side
    return 0
