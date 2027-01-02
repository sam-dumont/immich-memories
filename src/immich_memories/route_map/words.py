"""The words on a map: figures in a corner and the credit, in ink with a fine rim, straight on
the land."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

import numpy as np

from immich_memories.route_map.ink import Pixels, Text, lay
from immich_memories.titles.map_colours import MapInk
from immich_memories.titles.map_look import contrast
from immich_memories.tracks.line import Floats

__all__ = [
    "BELOW",
    "CORNERS",
    "LEADING",
    "MARGIN",
    "Corner",
    "credit_lines",
    "in_corner",
    "quietest",
    "write",
]

# Whether words stand on the right, and at the top.
Corner = tuple[bool, bool]
CORNERS: tuple[Corner, ...] = ((False, False), (True, False), (False, True), (True, True))

# In pixels of a frame 1080 on its short side. The credit is only a credit: as small as it reads.
_LARGE, _SMALL, _CREDIT = 112, 80, 13
MARGIN, _ABOVE, BELOW = 96, 64, 80
LEADING, _CREDIT_LEADING = 1.18, 1.35
# The credit's part of a wide frame's width: rather two lines than one right across.
_CREDIT_WIDE = 0.30
# The contrast words need on the ground itself.
_READS = 4.5


def in_corner(words: Sequence[str], size: tuple[int, int], corner: Corner) -> list[Text]:
    """Words in a corner of a frame this large, the first line large."""
    (wide, high), (on_the_right, at_the_top) = size, corner
    unit = min(size) / 1080
    lines = []
    # Long units in a narrow film: smaller, and all of it.
    room = wide - 2 * MARGIN * unit
    for number, line in enumerate(words):
        text = Text(line, (0, 0), round((_SMALL if number else _LARGE) * unit))
        text = text._replace(weight="SemiBold" if number else "Bold")
        lines.append(text._replace(size=min(text.size, math.floor(text.size * room / text.wide))))
    tall = LEADING * sum(line.size for line in lines)
    top = _ABOVE * unit if at_the_top else high - BELOW * unit - tall
    for number, text in enumerate(lines):
        left = wide - MARGIN * unit - text.wide if on_the_right else MARGIN * unit
        lines[number] = text._replace(at=(left, top))
        top += LEADING * text.size
    return lines


def quietest(
    words: Sequence[str], ground: Pixels, way: Floats, ink: MapInk, on_the_right: bool | None = None
) -> Corner:
    """The corner for words: without the way in it if there is one, then one they read on, then
    one on the wanted side, then the one with the calmest ground."""
    if not words:
        return CORNERS[0]
    size = ground.shape[1], ground.shape[0]
    room = 30 * min(size) / 1080

    def worth(corner: Corner) -> tuple[int, bool, bool, float]:
        boxes = np.array([line.box for line in in_corner(words, size, corner)])
        left, top = (boxes[:, :2].min(axis=0) - room).astype(int).tolist()
        right, bottom = (boxes[:, 2:].max(axis=0) + room).astype(int).tolist()
        crossed = np.all((way > (left, top)) & (way < (right, bottom)), axis=1).sum()
        part = ground[max(0, top) : bottom, max(0, left) : right].reshape(-1, 3).astype(float)
        reads = np.percentile(contrast(np.array(ink.letters, float), part), 5)
        light = part @ np.array([0.2126, 0.7152, 0.0722])
        return (
            int(crossed),
            bool(reads < _READS),
            on_the_right not in (None, corner[0]),
            float(light.std()),
        )

    return min(CORNERS, key=worth)


def credit_lines(credit: str, size: tuple[int, int], taken: Corner = (False, False)) -> list[Text]:
    """A credit at the bottom, small, on the side the figures leave free."""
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
    top = high - 34 * unit - _CREDIT_LEADING * letters * len(lines)
    return [
        line._replace(
            at=(
                side if taken == (True, False) else wide - side - line.wide,
                top + _CREDIT_LEADING * letters * number,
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
