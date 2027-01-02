"""Where a person stands on a photo and the outline they make, small enough to keep for every photo.

A run of one person cuts from picture to picture while they stay in the same place, so two photos go
together when the outlines do: both brought to the same height, the head on the same spot, in
their true proportions. Clothes and surroundings don't count, they are what changes.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from dataclasses import asdict, dataclass

import numpy as np

# As in `photos.found_heads`, which this branch does not have yet.
Box = tuple[float, float, float, float]

__all__ = ["Body", "Seen", "body_of", "how_large", "likeness", "read_body", "written_body"]

# What the model sees on a photo: how sure it is of each person, their box by its centre and size
# in shares of the photo, and their outline on a coarse square grid, above 0 where they are.
Seen = tuple[np.ndarray, np.ndarray, np.ndarray]

# The outline is kept on a grid this high and wide, the head at the middle of its top.
_HIGH, _WIDE = 80, 112
# How sure the model has to be of the person, and of somebody beside them.
_SURE, _ALSO_THERE = 0.6, 0.5
# Two people share less of the smaller one's box than this.
_TWICE = 0.6
# Nearer to an edge than this, the photo cuts the person off there.
_AT_THE_EDGE, AT_THE_BOTTOM = 0.005, 0.985
# The share of the photo's height a body has: a smaller one has too few pixels to fill a screen.
_LEAST, _MOST = 0.22, 0.97
# A body is this many heads high at least, or it is a portrait.
_HEADS = 3.0
# People beside them may cover this much of what the person does.
_COMPANY = 0.6


@dataclass(frozen=True, slots=True)
class Body:
    """One person: their box in shares of the photo, whether its bottom edge cuts them off, and
    their outline."""

    left: float
    top: float
    right: float
    bottom: float
    cut: bool
    outline: bytes

    @property
    def box(self) -> Box:
        return self.left, self.top, self.right, self.bottom

    @property
    def height(self) -> float:
        return self.bottom - self.top

    @property
    def middle(self) -> float:
        return (self.left + self.right) / 2


def body_of(seen: Seen, face: Box, size: tuple[int, int]) -> Body | None:
    """The body under this face on a photo of so many pixels across and down; None where the photo
    cuts it off anywhere but at the bottom, where it is small, or where others stand beside it."""
    scores, boxes, masks = seen
    middle, high = (face[0] + face[2]) / 2, (face[1] + face[3]) / 2
    under = [
        (row, box)
        for row, box in enumerate(_corners(boxes))
        if scores[row] >= _SURE
        and box[0] <= middle <= box[2]
        and box[1] <= high <= (box[1] + box[3]) / 2
    ]
    if not under:
        return None
    row, (left, top, right, bottom) = min(
        under, key=lambda one: abs((one[1][0] + one[1][2]) / 2 - middle)
    )
    high_as = bottom - top
    if min(left, 1 - right, top) < _AT_THE_EDGE or not _LEAST <= high_as <= _MOST:
        return None
    if high_as < _HEADS * (face[3] - face[1]) or _beside(row, scores, masks) > _COMPANY:
        return None
    outline = _outline(masks[row], middle, top, high_as, size)
    return Body(left, top, right, bottom, bottom > AT_THE_BOTTOM, np.packbits(outline).tobytes())


def how_large(seen: Seen) -> list[float]:
    """How large each person on a picture is, as the side of a square in shares of it."""
    scores, boxes, _masks = seen
    corners, people = list(_corners(boxes)), list[Box]()
    for row in np.argsort(-scores):
        if scores[row] < _SURE:
            break
        if not any(_the_same(corners[row], other) for other in people):
            people.append(corners[row])
    return [((right - left) * (bottom - top)) ** 0.5 for left, top, right, bottom in people]


def _the_same(one: Box, other: Box) -> bool:
    """Two boxes that mostly cover each other are one person the model found twice."""
    wide = min(one[2], other[2]) - max(one[0], other[0])
    high = min(one[3], other[3]) - max(one[1], other[1])
    smaller = min((box[2] - box[0]) * (box[3] - box[1]) for box in (one, other))
    return wide > 0 and high > 0 and wide * high > _TWICE * smaller


def _corners(boxes: np.ndarray) -> Iterator[Box]:
    for x, y, wide, high in boxes.tolist():
        yield x - wide / 2, y - high / 2, x + wide / 2, y + high / 2


def _beside(row: int, scores: np.ndarray, masks: np.ndarray) -> float:
    """How much others cover, in shares of what this person does."""
    own = masks[row] > 0
    others = [masks[n] > 0 for n in range(len(scores)) if n != row and scores[n] > _ALSO_THERE]
    return sum(int((other & ~own).sum()) for other in others) / max(1, int(own.sum()))


def _outline(
    mask: np.ndarray, middle: float, top: float, high: float, size: tuple[int, int]
) -> np.ndarray:
    import cv2

    rows, columns = mask.shape
    # One step of the grid is as long across as down, whatever the photo's shape.
    down, across = _HIGH / high, _HIGH / high * size[0] / size[1]
    onto = np.array(
        [[across / columns, 0, _WIDE / 2 - middle * across], [0, down / rows, -top * down]]
    )
    drawn = cv2.warpAffine(
        mask.astype(np.float32),
        onto,
        (_WIDE, _HIGH),
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(-9.0,),
    )
    return drawn > 0


def likeness(one: Body, other: Body) -> float:
    """How much of the two outlines is the same, from 0 to 1."""
    if one.cut != other.cut:
        return 0.0
    first, second = (np.frombuffer(body.outline, np.uint8) for body in (one, other))
    together = int(np.bitwise_count(first | second).sum())
    return int(np.bitwise_count(first & second).sum()) / max(1, together)


def written_body(body: Body | None) -> str:
    """The body as text, for the store; a photo without one is kept as that."""
    if body is None:
        return ""
    return json.dumps(asdict(body) | {"outline": base64.b64encode(body.outline).decode()})


def read_body(text: str) -> Body | None:
    if not text:
        return None
    row = json.loads(text)
    return Body(**row | {"outline": base64.b64decode(row["outline"])})
