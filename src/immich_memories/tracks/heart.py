"""How fast a heart beat, where a recording can be believed about it.

Heart rate stays with the line in the store. Only the owner's render worker receives it to
draw the map. Logs, reports and errors leave it out.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from immich_memories.tracks.line import Line

__all__ = ["told_heart"]

# Beats a minute that a heart on the move can have.
_LEAST, _MOST = 30.0, 230.0
# Beats on fewer points than this say too little of the way.
_KNOWN = 0.9
# No heart changes by this much in these seconds: a strap slipped, or a watch counts steps. Once an
# hour is a slip.
_LEAPS, _WITHIN_S = 30.0, 5.0
# Nor does one stay on one number for as long as this.
_STUCK_S = 300.0


def told_heart(line: Line) -> Line:
    """The line with its heart rate, or without when what wrote it wasn't a heart."""
    beats = np.where((line.hearts >= _LEAST) & (line.hearts <= _MOST), line.hearts, np.nan)
    known = np.isfinite(beats)
    if not known.any() or known.mean() < _KNOWN:
        return _without(line)
    times, values = line.times[known], beats[known]
    changed = np.diff(values)
    leaps = (np.abs(changed) >= _LEAPS) & (np.diff(times) <= _WITHIN_S)
    # A pause breaks a run of identical readings. No sample stands for the missing minutes.
    since = np.diff(times)
    elapsed = np.cumsum(np.minimum(since, 10.0))
    breaks = (changed != 0) | (since > 10.0)
    changes = np.concatenate(([0.0], elapsed[breaks], elapsed[-1:]))
    if leaps.sum() > np.ceil(line.seconds / 3600) or np.diff(changes).max() > _STUCK_S:
        return _without(line)
    return replace(line, hearts=beats)


def _without(line: Line) -> Line:
    return replace(line, hearts=np.full(len(line), np.nan))
