"""Moving what the film shows of two videos, so that they cut where somebody can walk on.

A video keeps the length selection gave it, so the film's length, its beats and its titles stay as
they are. The first one then ends at the moment they meet, and the next one starts there, wherever
in the video that is.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from immich_memories.analysis.clips.budget import LONGEST_EXCHANGE_SECONDS

__all__ = ["Shown", "moved_windows"]

# Start and end, in seconds of the video.
Window = tuple[float, float]
# Rounding: a video's own length and the moments read in it differ by less.
_NOTHING = 0.02


@dataclass(frozen=True, slots=True)
class Shown:
    """What the film shows of a video. `spoken` is the stretches of speech in it."""

    window: Window
    video_seconds: float
    spoken: Sequence[Sequence[float]] = ()


def moved_windows(
    before: Shown, after: Shown, met: Window, reach: Window
) -> tuple[Window, Window] | None:
    """Both windows with the cut at `met`, one moment in each video. None when a video has no
    footage for it, or would start or end inside a sentence.

    `reach` is the seconds the change itself plays before the cut and after it: both videos show
    under it, so the first goes on for so long, and the next one has started."""
    windows = (
        (met[0] - (before.window[1] - before.window[0]), met[0]),
        (met[1], met[1] + after.window[1] - after.window[0]),
    )
    shown = (
        (windows[0][0], windows[0][1] + reach[1]),
        (windows[1][0] - reach[0], windows[1][1]),
    )
    for video, window, footage in zip((before, after), windows, shown, strict=True):
        there = footage[0] >= -_NOTHING and footage[1] <= video.video_seconds + _NOTHING
        if not there or _cuts_speech(video, window):
            return None
    return windows


def _cuts_speech(video: Shown, window: Window) -> bool:
    """A stretch longer than any exchange the film keeps is no sentence: music, a crowd, wind."""
    sentences = [heard for heard in video.spoken if heard[1] - heard[0] <= LONGEST_EXCHANGE_SECONDS]
    return any(start < edge < end for start, end in sentences for edge in window)
