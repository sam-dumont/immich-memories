"""Photos drawn for the tests: a view over a sea, and an opening in a dark wall onto it."""

from __future__ import annotations

import cv2
import numpy as np

WIDE, HIGH = 720, 960
SKY, SEA, WALL = (232, 206, 188), (176, 138, 104), (22, 24, 26)
HORIZON = 0.46


def view(horizon: float = HORIZON, tilt: float = 0.0) -> np.ndarray:
    """A bright sky over a sea, with a little grain as on a photo."""
    rows = np.arange(HIGH)[:, None] + 0.5
    line = (horizon + tilt * (np.arange(WIDE)[None] / WIDE - 0.5)) * HIGH
    picture = np.where((rows < line)[..., None], np.uint8(SKY), np.uint8(SEA)).astype(np.float32)
    return grain(picture)


def grain(picture: np.ndarray) -> np.ndarray:
    noise = np.random.default_rng(5).normal(0, 2, picture.shape)
    return np.clip(picture + noise, 0, 255).astype(np.uint8)


def arch(left=0.18, right=0.86, top=0.1, rise=0.18, bottom=0.62) -> np.ndarray:
    """An upright arch like the approved one, in shares of the photo: a round top on straight
    sides, ending at the bottom on a railing."""
    turn = np.linspace(np.pi, 2 * np.pi, 60)
    middle, half = (left + right) / 2, (right - left) / 2
    over = np.stack([middle + np.cos(turn) * half, top + rise * (1 + np.sin(turn))], 1)
    return np.vstack([[left, bottom], over, [right, bottom]])


def through(outline: np.ndarray, view: np.ndarray, wall=WALL) -> np.ndarray:
    inside = mask(outline)
    picture = grain(np.full(view.shape, wall, np.float32))
    picture[inside > 0] = view[inside > 0]
    return picture


def mask(outline: np.ndarray) -> np.ndarray:
    mask = np.zeros((HIGH, WIDE), np.uint8)
    return cv2.fillPoly(mask, [np.round(outline * [WIDE, HIGH]).astype(np.int32)], 1)
