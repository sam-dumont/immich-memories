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
    paper = (np.ptp(image, axis=2) < 45) & (gray > 120)
    coverage = paper.mean()
    if coverage >= 0.5 and _writing(gray, full=coverage >= 0.75):
        return True
    if coverage > 0.9:
        return _scattered_notes(gray)
    sheet = _sheet(paper)
    if sheet is None:
        return False
    return _writing(_flatten(gray, sheet), full=True) or _panels(
        _flatten(paper.astype(np.uint8), sheet)
    )


def _panels(paper: np.ndarray) -> bool:
    """A printed contact sheet has several blocks separated by pale gutters."""
    boxes = cv2.connectedComponentsWithStats((paper == 0).astype(np.uint8))[2][1:]
    height, width = paper.shape
    panels = [
        area
        for _, _, w, h, area in boxes
        if w >= width / 10 and h >= height / 10 and area > w * h * 0.8
    ]
    return len(panels) >= 4 and sum(panels) > paper.size * 0.4


def _scattered_notes(gray: np.ndarray) -> bool:
    """Short handwritten entries can cover a sheet without forming long printed lines."""
    ink = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, np.ones((13, 13), np.uint8))
    boxes = cv2.connectedComponentsWithStats((ink > 30).astype(np.uint8))[2][1:]
    height, width = gray.shape
    marks = [
        (3 * y // height, 3 * x // width)
        for x, y, w, h, area in boxes
        if 3 <= h < height * 0.15 and 2 <= w < width * 0.15 and area >= 8
    ]
    return len(marks) >= 24 and len(set(marks)) >= 6


def _sheet(paper: np.ndarray) -> np.ndarray | None:
    """A pale, flat sheet on a contrasting surface. Its contents can be coloured."""
    mask = cv2.morphologyEx(paper.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for outline in contours:
        area = cv2.contourArea(outline)
        if not 0.18 * mask.size <= area <= 0.94 * mask.size:
            continue
        shape = cv2.approxPolyDP(outline, 0.025 * cv2.arcLength(outline, True), True)
        if len(shape) == 4 and cv2.isContourConvex(shape):
            width, height = cv2.minAreaRect(outline)[1]
            if area > 0.9 * width * height:
                return shape.reshape(4, 2).astype(np.float32)
    return None


def _flatten(image: np.ndarray, sheet: np.ndarray) -> np.ndarray:
    w = round(float(np.linalg.norm(sheet[0] - sheet[1])))
    h = round(float(np.linalg.norm(sheet[0] - sheet[3])))
    plane = np.asarray([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    return cv2.warpPerspective(image, cv2.getPerspectiveTransform(sheet, plane), (w, h))


def _writing(gray: np.ndarray, *, full: bool) -> bool:
    # Compare ink with its local background so a shadow across the page is harmless.
    ink = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, np.ones((13, 13), np.uint8))
    strokes = (ink > 30).astype(np.uint8)
    return any(_rows_across(side, full=full) for side in (strokes, strokes.T))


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


def untrimmed_scan(preview: bytes | None) -> bool:
    """A monochrome exposure held askew against the black surround of a scanner."""
    if not preview:
        return False
    try:
        pixels = cv2.imdecode(np.frombuffer(preview, np.uint8), cv2.IMREAD_REDUCED_COLOR_8)
    except cv2.error:
        return False
    if pixels is None or min(pixels.shape[:2]) < 48:
        return False
    black = pixels.max(axis=2) < 14
    if black.mean() < 0.1 or (np.ptp(pixels, axis=2) > 10).mean() > 0.05:
        return False
    band = max(2, min(black.shape) // 32)
    sides = (black[:band], black[-band:], black[:, :band], black[:, -band:])
    if sum(side.mean() > 0.6 for side in sides) < 3:
        return False
    outlines, _ = cv2.findContours(
        (~black).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    return any(_skewed_border(outline, black.shape) for outline in outlines)


def _skewed_border(outline: np.ndarray, size: tuple[int, int]) -> bool:
    # Preserve ordinary black mats. Look for a long oblique edge on the print
    # itself, even if a hand obscures a corner of it.
    if cv2.contourArea(outline) < size[0] * size[1] / 3:
        return False
    polygon = cv2.approxPolyDP(outline, 0.025 * cv2.arcLength(outline, True), True)
    edges = np.abs(polygon - np.roll(polygon, 1, axis=0)).reshape(-1, 2)
    return any(
        max(x / size[1], y / size[0]) > 0.5 and 0.02 * max(x, y) < min(x, y) < 0.25 * max(x, y)
        for x, y in edges
    )
