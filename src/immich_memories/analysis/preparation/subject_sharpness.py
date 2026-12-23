"""Whether a picture the frame measure calls soft is blurred where it matters.

`pixel_facts` measures the whole frame, and a line calls a picture SOFT when that measure is in
the library's lowest tenth. A portrait in front of a blurred background lands there, and so does
a coast under a clear sky. This asks the largest face instead, on the same small tile.

It is asked about few pictures: those that may join a shared screen, and those of a moment a
short film left out for the mark alone. The preview is the one the run already holds, and
nothing here is stored, so no picture is read again for it.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from typing import Any, NamedTuple

import sqlalchemy as sa

from immich_memories.analysis.preparation.pixels import PRODUCER_KEY, tile_edges
from immich_memories.db import Store
from immich_memories.db.tables import pixel_facts_thresholds

Box = tuple[float, float, float, float]

FACE_SHARP = "face sharp"
FACE_BLURRED = "face blurred"
NO_FACE = "no face"
# A Live Photo whose clip moves: its still is one frame of something happening.
IN_MOTION = "live photo in motion"
NOT_MEASURED = "not measured"

# A smaller face has too few pixels on the 400-pixel tile for its edges to be counted.
SMALLEST_FACE_PIXELS = 16
# A face is blurred only when both say so: its edges are under half the library's line, and
# under 4 % of its own contrast. The first alone refuses a sharp face in dim light, whose edges
# are as faint as the rest of it. On 96 public faces, as they are or at half their light, no
# sharp one is refused. Blurred by 2 pixels of the tile, 98 % are caught, by 1.5 pixels 81 %.
# Motion along one line is caught least: a third of the faces smeared over 10 pixels.
FACE_LINE = 0.5
FACE_EDGES_OF_CONTRAST = 0.04


class FaceDetail(NamedTuple):
    """How much a face's edges vary, and how much its light does."""

    edges: float
    contrast: float

    def blurred(self, soft_below: float) -> bool:
        return (
            self.edges < soft_below * FACE_LINE
            and self.edges < self.contrast * FACE_EDGES_OF_CONTRAST
        )


def face_detail(preview: bytes, faces: Sequence[Box]) -> FaceDetail | None:
    """The largest face's detail, or None when none is big enough on the tile to measure.

    ``faces`` are (left, top, right, bottom) shares of the frame.
    """
    luma, edges = tile_edges(preview)
    height, width = edges.shape
    boxes = [
        (
            max(0, int(left * width)),
            max(0, int(top * height)),
            int(right * width),
            int(bottom * height),
        )
        for left, top, right, bottom in faces
    ]
    left, top, right, bottom = max(
        boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), default=(0, 0, 0, 0)
    )
    if min(right - left, bottom - top) < SMALLEST_FACE_PIXELS:
        return None
    face = slice(top, bottom), slice(left, right)
    return FaceDetail(float(edges[face].var()), float(luma[face].var()))


def soft_line(store: Store) -> float | None:
    """The sharpness the library calls soft below, or None before it was ever measured."""
    t = pixel_facts_thresholds
    with store.connect() as connection:
        return connection.execute(
            sa.select(t.c.value).where(
                t.c.name == "sharpness_p10", t.c.producer_key == PRODUCER_KEY
            )
        ).scalar()


def subject_reading(
    store: Store,
    read_preview: Callable[[str], bytes | None],
    face_boxes: Callable[[Any], Sequence[Box]] | None,
    moving: Collection[str] = (),
) -> Callable[[Any], str]:
    """What an asset's subject says about its sharpness: a face's answer, or why there is none.

    ``moving`` are the Live Photos whose clip measured as motion.
    """

    def read(asset: Any) -> str:
        line = soft_line(store)
        preview = read_preview(asset.id) if line is not None else None
        if line is None or not preview:
            return NOT_MEASURED
        faceless = IN_MOTION if asset.id in moving else NO_FACE
        return _face_reading(preview, face_boxes(asset) if face_boxes else (), line) or faceless

    return read


def _face_reading(preview: bytes, faces: Sequence[Box], line: float) -> str | None:
    """The largest face's answer, None when there is no face to ask."""
    try:
        detail = face_detail(preview, faces)
    except (OSError, ValueError):  # an unreadable preview says nothing
        return NOT_MEASURED
    if detail is None:
        return None
    return FACE_BLURRED if detail.blurred(line) else FACE_SHARP


def sharp_enough_to_add(reading: str, *, marked: bool) -> bool:
    """Whether a picture nothing asked for may be added: a face answers for it, and without
    one the frame's own mark does, unless the blur is a Live Photo's movement."""
    if reading in (FACE_SHARP, FACE_BLURRED):
        return reading == FACE_SHARP
    return reading == IN_MOTION or not marked
