"""Whether a picture's subject is blurred, whatever the rest of its frame is.

`pixel_facts` measures the whole frame, and a line calls a picture SOFT when that measure is in
the library's lowest tenth. A portrait in front of a blurred background lands there, and so does
a coast under a clear sky: most of the frame has no edges, and the average says nothing about
the subject. This reads the same measure, on the same small tile, over the subject alone:

* the largest face, when one is big enough on the tile to measure;
* else, on a frame called SOFT, the sharpest part of its middle.

It is asked about the few pictures that may join a shared screen, from the preview the run
already holds. Nothing here is stored, so no picture is read again for it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import sqlalchemy as sa

from immich_memories.analysis.preparation.pixels import PRODUCER_KEY, edges_of
from immich_memories.db import Store
from immich_memories.db.tables import pixel_facts_thresholds

Box = tuple[float, float, float, float]

# A smaller face has too few pixels on the 400-pixel tile for its edges to be counted.
SMALLEST_FACE_PIXELS = 16
# Skin is smooth, so a sharp face sits lower than a sharp frame. On 70 public photos with a
# face, every sharp one measured above half of their library's line; blurred by 1.5 pixels of
# the tile, none did.
FACE_LINE = 0.5
# The part looked for in a picture with no face: a third of the frame each way.
PARTS = 3


def subject_is_soft(
    preview: bytes, faces: Sequence[Box], soft_below: float, *, frame_soft: bool
) -> bool:
    """Whether the subject of ``preview`` is blurred, against the library's own line.

    ``faces`` are (left, top, right, bottom) shares of the frame, and ``frame_soft`` is what
    the whole frame's stored measure says.
    """
    edges = edges_of(preview)
    height, width = edges.shape
    boxes = [
        (int(left * width), int(top * height), int(right * width), int(bottom * height))
        for left, top, right, bottom in faces
    ]
    left, top, right, bottom = max(
        boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), default=(0, 0, 0, 0)
    )
    if min(right - left, bottom - top) >= SMALLEST_FACE_PIXELS:
        face = edges[max(0, top) : bottom, max(0, left) : right]
        return float(face.var()) < soft_below * FACE_LINE
    return frame_soft and _sharpest_middle_part(edges) < soft_below


def _sharpest_middle_part(edges: Any) -> float:
    """The most detailed third of the frame that no border touches: a sharp corner is no subject."""
    height, width = (size // PARTS for size in edges.shape)
    return max(
        float(edges[top : top + height, left : left + width].var())
        for top in (height // 2, height, height + height // 2)
        for left in (width // 2, width, width + width // 2)
    )


def soft_line(store: Store) -> float | None:
    """The sharpness the library calls soft below, or None before it was ever measured."""
    t = pixel_facts_thresholds
    with store.connect() as connection:
        return connection.execute(
            sa.select(t.c.value).where(
                t.c.name == "sharpness_p10", t.c.producer_key == PRODUCER_KEY
            )
        ).scalar()


def subject_softness(
    store: Store,
    read_preview: Callable[[str], bytes | None],
    face_boxes: Callable[[Any], Sequence[Box]] | None,
) -> Callable[[Any, bool], bool]:
    """Ask whether an asset's subject is blurred, given what its whole frame measured.

    The frame's own answer stands when the preview or the library's line is missing.
    """

    def soft(asset: Any, frame_soft: bool) -> bool:
        line = soft_line(store)
        preview = read_preview(asset.id) if line is not None else None
        if line is None or not preview:
            return frame_soft
        faces = face_boxes(asset) if face_boxes is not None else ()
        try:
            return subject_is_soft(preview, faces, line, frame_soft=frame_soft)
        except (OSError, ValueError):  # an unreadable preview says nothing new
            return frame_soft

    return soft
