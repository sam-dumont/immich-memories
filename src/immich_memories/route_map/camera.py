"""Cameras over flat ground. Each is one matrix, from metres on the ground to pixels."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from immich_memories.tracks.line import Floats


@dataclass(frozen=True, eq=False)
class Camera:
    """`matrix` takes (x, y, 1) to (right * d, down * d, d), where d is the distance ahead.

    `scales` is the metres a pixel covers, row by row, and `haze` how much of the ground the air
    hides there: all of it above the horizon. Nothing nearer than `nearest` metres is seen.
    """

    matrix: Floats = field(repr=False)
    scales: Floats = field(repr=False)
    haze: Floats = field(repr=False)
    nearest: float = 0.0

    def project(self, x: Floats | float, y: Floats | float) -> tuple[Floats, Floats]:
        """Pixels, one row a point, and how far ahead each is; behind the camera is below 0."""
        points = np.stack([np.atleast_1d(x), np.atleast_1d(y)], axis=-1)
        seen = points @ self.matrix[:, :2].T + self.matrix[:, 2]
        ahead = seen[:, 2]
        safe = np.where(np.abs(ahead) < 1e-9, 1e-9, ahead)
        return seen[:, :2] / safe[:, None], ahead


def from_above(
    x: float, y: float, scale: float, middle: tuple[float, float], height: int
) -> Camera:
    """North up: (x, y) sits at the pixel `middle`, and a pixel covers `scale` metres."""
    matrix = np.array(
        [
            [1 / scale, 0, middle[0] - x / scale],
            [0, 1 / scale, middle[1] - y / scale],
            [0.0, 0.0, 1.0],
        ]
    )
    return Camera(matrix, np.full(height, scale), np.zeros(height))


@dataclass(frozen=True)
class Behind:
    """Where a tilted camera looks: a place, from `distance` metres, `pitch` degrees down, and
    towards `heading` degrees clockwise from north."""

    x: float
    y: float
    distance: float
    pitch: float
    heading: float


def tilted(look: Behind, focal: float, middle: tuple[float, float], height: int) -> Camera:
    """The ground seen at an angle, with the place looked at on the pixel `middle`."""
    down, turn = math.radians(look.pitch), math.radians(look.heading)
    ahead = np.array(
        [math.sin(turn) * math.cos(down), -math.cos(turn) * math.cos(down), -math.sin(down)]
    )
    right = np.array([math.cos(turn), math.sin(turn), 0.0])
    up = np.array(
        [math.sin(turn) * math.sin(down), -math.cos(turn) * math.sin(down), math.cos(down)]
    )
    eye = np.array([look.x, look.y, 0.0]) - ahead * look.distance
    axes = np.stack([right, -up, ahead])
    lens = np.array([[focal, 0, middle[0]], [0, focal, middle[1]], [0, 0, 1.0]])
    matrix = lens @ np.column_stack([axes[:, 0], axes[:, 1], -axes @ eye])
    # Straight down the middle of each row: how steeply it looks down says how far the ground is.
    rows = (np.arange(height) + 0.5 - middle[1]) / focal
    steep = math.sin(down) + rows * math.cos(down)
    far = eye[2] / np.maximum(steep, 1e-3)
    share = np.maximum(far / look.distance - 1.3, 0) / 5
    haze = np.where(steep <= 1e-3, 1.0, 1 - np.exp(-(share**1.5)))
    # The ground is drawn out towards the horizon; a scale in between keeps it sharp and calm.
    slant = np.sqrt(np.maximum(steep / np.sqrt(1 + rows**2), 0.12))
    return Camera(matrix, far / focal / slant, haze, 0.1 * look.distance)
