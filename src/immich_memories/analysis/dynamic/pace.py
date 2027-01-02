"""Share the time left for single photos after the film has paid for its units."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from itertools import pairwise
from statistics import median

from immich_memories.analysis.dynamic.balance import Room
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.timing import ROUNDING


def _quick(shots: Sequence[CutShot], free: set[str]) -> list[str]:
    gaps = [
        abs((right.own_date - left.own_date).total_seconds())
        if left.own_date is not None and right.own_date is not None
        else None
        for left, right in pairwise(shots)
    ]
    known = [gap for gap in gaps if gap is not None]
    if not known:
        return []
    close = median(known) / 2
    longest: list[str] = []
    run: list[str] = []
    for (left, right), gap in zip(pairwise(shots), gaps, strict=True):
        if gap is None or gap >= close or left.asset_id not in free or right.asset_id not in free:
            run = []
            continue
        if not run:
            run.append(left.asset_id)
        run.append(right.asset_id)
        if len(run) > len(longest):
            longest = run
    return longest if len(longest) >= 4 else []


def _weights(shots: Sequence[CutShot], free: set[str]) -> dict[str, float]:
    photos = [shot.asset_id for shot in shots if not shot.moving]
    weights = dict.fromkeys(photos[:1], 1.1)
    weights.update(dict.fromkeys(photos[-2:], 1.2))
    weights.update(dict.fromkeys(_quick(shots, free), 0.75))
    for n, (before, moment) in enumerate(pairwise(shots)):
        if before.favourite and moment.favourite:
            weights[before.asset_id] = 1.25
            if n + 2 < len(shots):
                weights[shots[n + 2].asset_id] = 1.25
    return {
        shot.asset_id: weights.get(shot.asset_id, 1.0) for shot in shots if shot.asset_id in free
    }


def _share(
    seconds: float, weights: dict[str, float], bounds: dict[str, tuple[float, float]]
) -> dict[str, float]:
    result: dict[str, float] = {}
    while weights:
        scale = seconds / sum(weights.values())
        trial = {
            key: max(bounds[key][0], min(bounds[key][1], weight * scale))
            for key, weight in weights.items()
        }
        left = seconds - sum(trial.values())
        if abs(left) <= ROUNDING:
            return result | trial
        # If time is left over the scale can only rise. Fix the longest photos
        # and share the rest again. With a shortfall only the shortest are fixed.
        limit = 1 if left > 0 else 0
        for key, length in trial.items():
            if length == bounds[key][limit]:
                result[key] = length
                seconds -= length
                del weights[key]
    return result


def paced(cut: SettledCut, lengths: Mapping[str, float]) -> dict[str, float]:
    """Keep the fitted film's length and give the closest run of photos a quicker pace."""
    room = Room(cut, {}, cut.taken)
    bounds = {}
    seconds = 0.0
    for shot in cut.shots:
        if shot.moving or not room.can_change(shot):
            continue
        length = lengths.get(shot.asset_id, shot.seconds)
        least = shot.seconds - room.can_give(shot)
        if length <= least:
            continue
        seconds += length
        most = min(cut.longest_photo, shot.seconds + room.can_take(shot))
        bounds[shot.asset_id] = least, most
    # A cut with holds past today's limit may not fit at any pace.
    if seconds > sum(most for _, most in bounds.values()):
        return dict(lengths)
    weights = _weights(cut.shots, set(bounds))
    if len(set(weights.values())) < 2:
        return dict(lengths)
    holds = _share(seconds, weights, bounds)
    result = dict(lengths)
    for shot in cut.shots:
        if shot.asset_id in holds:
            if abs(holds[shot.asset_id] - shot.seconds) <= ROUNDING:
                result.pop(shot.asset_id, None)
            else:
                result[shot.asset_id] = holds[shot.asset_id]
    return result
