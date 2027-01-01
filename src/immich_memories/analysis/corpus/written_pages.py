"""Identify a whole page of writing in a cached preview, without reading its words."""

from __future__ import annotations

import cv2
import numpy as np


def page_of_writing(preview: bytes | None) -> bool:
    """A pale sheet bearing rows of small print or handwriting, in either orientation.

    A sign, a bib and a cake can all carry text. Require the writing to be distributed
    over the page, and the page itself to fill the picture. A photograph of a sheet
    on a desk can have a narrower border of paper than a digital card.
    """
    if not preview:
        return False
    try:
        pixels = cv2.imdecode(np.frombuffer(preview, np.uint8), cv2.IMREAD_REDUCED_COLOR_2)
    except cv2.error:
        return False
    if pixels is None or min(pixels.shape[:2]) < 48:
        return False
    scale = 640 / max(pixels.shape)
    image = cv2.resize(pixels, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    paper = ((np.ptp(image, axis=2) < 45) & (gray > 120)).mean()
    if paper < 0.5:
        return False

    # Compare ink with its local background so a shadow across the page is harmless.
    ink = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, np.ones((13, 13), np.uint8))
    strokes = (ink > 30).astype(np.uint8)
    return any(_rows_across(side, full=paper >= 0.75) for side in (strokes, strokes.T))


def _rows_across(strokes: np.ndarray, *, full: bool) -> bool:
    # Join neighbouring letters, leaving gaps between lines.
    rows = cv2.morphologyEx(strokes, cv2.MORPH_CLOSE, np.ones((3, 14), np.uint8))
    boxes = cv2.connectedComponentsWithStats(rows)[2][1:]
    height, width = strokes.shape
    lines = [
        (int(y), int(w)) for _, y, w, h, _ in boxes if h >= 3 and w > max(width * 0.08, h * 2.5)
    ]
    if len(lines) < (6 if full else 8):
        return False
    starts = [y for y, _ in lines]
    return max(starts) - min(starts) >= height / 3 and sum(w for _, w in lines) >= width * (
        1.5 if full else 4
    )
