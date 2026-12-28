"""The words on a map, in ink with a fine rim, straight on the land."""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np

from immich_memories.route_map.ink import Pixels, Text, lay
from immich_memories.titles.map_colours import MapInk

__all__ = ["credit_lines", "write"]

# In pixels of a frame 1080 on its short side. The credit is only a credit: as small as it reads.
_CREDIT, _LEADING = 13, 1.35
# The credit's part of a wide frame's width: rather two lines than one right across.
_CREDIT_WIDE = 0.30


def credit_lines(credit: str, size: tuple[int, int]) -> list[Text]:
    """A credit at the bottom, right and small."""
    if not credit:
        return []
    (wide, high), unit = size, min(size) / 1080
    letters, side = max(9, round(_CREDIT * unit)), 40 * unit
    room = wide - 2 * side if high >= wide else _CREDIT_WIDE * wide
    lines = [Text("", (0, 0), letters, "Medium")]
    # A sign of copyright stays with the name after it.
    for word in credit.replace("© ", "©\N{NO-BREAK SPACE}").split(" "):
        longer = lines[-1]._replace(words=f"{lines[-1].words} {word}".strip())
        if longer.wide > room:
            lines.append(longer._replace(words=word))
        else:
            lines[-1] = longer
    top = high - 34 * unit - _LEADING * letters * len(lines)
    return [
        line._replace(
            at=(
                wide - side - line.wide,
                top + _LEADING * letters * number,
            )
        )
        for number, line in enumerate(lines)
    ]


def write(frame: Pixels, words: Iterable[tuple[Text, float]], ink: MapInk) -> None:
    """Lines onto a frame, each with how much of it shows."""
    shown = [(line, share) for line, share in words if share > 0 and line.words]
    if not shown:
        return
    # Only the rows with words on them: the credit of a map is two small lines.
    tall = max(line.size for line, _ in shown)
    # An even row, for `round` takes a half to the even side.
    top = max(0, min(line.box[1] for line, _ in shown) - tall) // 2 * 2
    frame = frame[top : max(line.box[3] for line, _ in shown) + tall]
    shown = [(line._replace(at=(line.at[0], line.at[1] - top)), share) for line, share in shown]
    letters, rims = np.zeros((2, *frame.shape[:2]), np.float32)
    for line, share in shown:
        line.onto(letters, rims, share)
    lay(frame, rims, ink.around)
    lay(frame, letters, ink.letters)
