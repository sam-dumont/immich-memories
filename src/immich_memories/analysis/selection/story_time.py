"""Each story's share of the film's time.

The slot allocation turns a story's weight into a number of shots; this turns that number into
seconds. A story's share is its part of the film's shots, so a story given three shots of
fourteen has three fourteenths of the time, whatever its clips could run to. Counting shots
alone let three talking videos take half of a month whose other stories had stills.

Nothing here caps a story: a period that is one event gave it nearly every shot, so nearly all
of the time is its own. The shares only say who pays when the film is over its length, and who
grows first when it is short.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

Rows = Sequence[Mapping[str, Any]]


def story_of(row: Mapping[str, Any]) -> str:
    return str(row.get("story_episode") or "")


def _held(rows: Rows) -> dict[str, float]:
    held: dict[str, float] = {}
    for row in rows:
        held[story_of(row)] = held.get(story_of(row), 0.0) + float(row.get("seconds") or 0.0)
    return held


class StoryTime:
    """The shots each story was given, and how its seconds compare with that part of the film."""

    def __init__(self, shots: Mapping[str, int]) -> None:
        self._shots = dict(shots)

    @classmethod
    def of(cls, rows: Rows) -> StoryTime:
        return cls(Counter(map(story_of, rows)))

    def copy(self) -> StoryTime:
        return StoryTime(self._shots)

    def give_up_a_shot(self, story: str) -> None:
        """The allocation itself shrinks: the story's share goes down with its shot."""
        self._shots[story] = max(1, self._shots.get(story, 1) - 1)

    def excess(self, rows: Rows, spare_seconds: float = 0.0) -> dict[str, float]:
        """Seconds each story of ``rows`` holds above its share (negative below it).

        The shares divide what ``rows`` hold, plus ``spare_seconds`` the film has yet to spend.
        A story that arrived after the allocation counts the shots it has.
        """
        held = _held(rows)
        shown = Counter(map(story_of, rows))
        shots = {story: self._shots.get(story, shown[story]) for story in held}
        each = (sum(held.values()) + spare_seconds) / max(1, sum(shots.values()))
        # Rounded to the timeline's microsecond: stories level with each other compare equal.
        return {story: round(seconds - shots[story] * each, 6) for story, seconds in held.items()}

    def room(self, rows: Rows, spare_seconds: float) -> dict[str, float]:
        """Seconds each story may still grow by before it passes its share of the longer film."""
        return {s: max(0.0, -over) for s, over in self.excess(rows, spare_seconds).items()}
