"""How many metres a recording climbed, or None where its altitudes can't be trusted to say.

A device counts its own climbing while it records. Prefer its total when the heights allow it.
Without a total, measure the climb twice, as finely as devices do it and coarsely enough that
only real hills are left. On the altitudes of a barometer the two are close. Where they aren't,
most of the climbing is the noise of the sensor, and no figure is better than a wrong one.
"""

from __future__ import annotations

import numpy as np

from immich_memories.tracks.line import Floats, Line

# Altitudes on fewer points than this say too little of the climbing.
_HEIGHTS_KNOWN = 0.9
# Heights are averaged over this much of the way, and a rise or a fall smaller than the step is
# none. Chosen against recordings that carry the total of their own device.
_FINE_M, _FINE_STEP_M = 60.0, 1.0
_COARSE_M, _COARSE_STEP_M = 200.0, 5.0
_AGREES = 0.8
# So little on a flat day is nothing to doubt the rest for.
_NO_MATTER_M = 20.0
# A step between two heights that is more than their distance, and more than this, is a jump.
_JUMP_M = 50.0


def device_climb(line: Line, total: float) -> float | None:
    """Keep the device's total unless its own heights rule that much climbing out."""
    known = np.isfinite(line.altitudes)
    along = line.along()
    positions, heights = along[known], line.altitudes[known]
    steps = np.diff(positions)
    if total > along[-1] or _has_jump(np.diff(heights), steps):
        return None
    if not len(steps):
        return total
    # Adding every uptick counts the same sensor wobble thousands of times.
    # Check the device against the same smoothed profile used for our own estimate.
    recorded = _rises(_averaged(positions, heights, _FINE_M), _FINE_STEP_M)
    # A rise and fall need two samples per averaging window. Where the file is
    # sparser, allow one coarse step per window. Cap the allowance at 40 m per
    # sparse kilometre or the 20 m we ignore on a flat day, whichever is greater.
    sparse = along[-1] - steps[steps <= _FINE_M / 2].sum()
    missed = min(_COARSE_STEP_M * sparse / _FINE_M, max(_NO_MATTER_M, sparse / 25))
    supported = recorded + missed
    return total if min(total * _AGREES, total - _NO_MATTER_M) <= supported else None


def climb_of(line: Line) -> float | None:
    """The metres climbed along a line."""
    known = np.isfinite(line.altitudes)
    if not _are_sure(line, known):
        return None
    along, heights = line.along()[known], line.altitudes[known]
    fine = _rises(_averaged(along, heights, _FINE_M), _FINE_STEP_M)
    coarse = _rises(_averaged(along, heights, _COARSE_M), _COARSE_STEP_M)
    return fine if coarse >= min(_AGREES * fine, fine - _NO_MATTER_M) else None


def highest_of(line: Line) -> float | None:
    """How high a line came, None where too few of its altitudes are known."""
    known = np.isfinite(line.altitudes)
    if not _are_sure(line, known):
        return None
    return float(_averaged(line.along()[known], line.altitudes[known], _FINE_M).max())


def _are_sure(line: Line, known: np.ndarray) -> bool:
    """Whether enough heights are known, and none of them is further up from the one before than
    along: a sensor that finds its height on the way jumps to it."""
    return known.mean() >= _HEIGHTS_KNOWN and not heights_jump(
        line.altitudes[known], line.along()[known]
    )


def heights_jump(heights: Floats, along: Floats) -> bool:
    """Whether neighbouring heights differ by more than 50 m and the distance travelled."""
    return _has_jump(np.diff(heights), np.diff(along))


def _has_jump(rises: Floats, steps: Floats) -> bool:
    return bool(np.any(np.abs(rises) > np.maximum(steps, _JUMP_M)))


def _averaged(along: Floats, heights: Floats, over: float) -> Floats:
    """The mean height around each point. By distance: what a sensor does while nobody moves
    isn't on the way."""
    area = np.append(0.0, np.cumsum((heights[1:] + heights[:-1]) / 2 * np.diff(along)))
    before = np.clip(along - over / 2, along[0], along[-1])
    after = np.clip(along + over / 2, along[0], along[-1])
    width = after - before
    mean = np.interp(after, along, area) - np.interp(before, along, area)
    return np.divide(mean, width, out=heights.copy(), where=width > 0)


def _rises(heights: Floats, step: float) -> float:
    """Every rise added up, from each low point to the next high one."""
    climbed = 0.0
    low = high = float(heights[0])
    rising = False
    for height in heights.tolist():
        if rising:
            high = max(high, height)
            if high - height >= step:
                climbed += high - low
                low, rising = height, False
        else:
            low = min(low, height)
            if height - low >= step:
                high, rising = height, True
    return climbed + (high - low if rising else 0.0)
