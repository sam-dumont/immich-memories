"""The signs on a map: the point that travels, and the places it has come to."""

from __future__ import annotations

import math

import cv2
import numpy as np

from immich_memories.route_map.ink import Pixels, Shares, lay
from immich_memories.titles.map_colours import Colour, MapInk
from immich_memories.tracks.line import Floats

__all__ = ["place", "point"]

_FINER = 4


def point(frame: Pixels, at: Floats, unit: float, ink: MapInk, share: float = 1.0) -> None:
    """The point that travels: a ring of ink around a light heart."""
    _soft(frame, at, 18 * unit, ink.shadow, 0.38 * share)
    for radius, colour in ((21, ink.rim), (17.5, ink.line), (8.5, ink.rim)):
        _shape(frame, at, _circle(radius * unit), colour, share)


def place(frame: Pixels, at: Floats, unit: float, ink: MapInk, share: float = 1.0) -> None:
    """A place on the way: a small diamond with a rim around it."""
    _soft(frame, at, 9 * unit, ink.shadow, 0.3 * share)
    for size, colour in ((12.5, ink.rim), (9.8, ink.line)):
        _shape(frame, at, _diamond(size * unit), colour, share)


def _diamond(size: float) -> Floats:
    tip = 1.2 * size
    return np.array([(0, -tip), (tip, 0), (0, tip), (-tip, 0)])


def _circle(radius: float) -> Floats:
    turn = np.linspace(0, 2 * math.pi, 49)[:-1]
    return radius * np.stack([np.cos(turn), np.sin(turn)], axis=1)


def _shape(frame: Pixels, at: Floats, corners: Floats, colour: Colour, share: float) -> None:
    """A shape around a place, placed between the pixels so that it glides."""
    room = math.ceil(float(np.abs(corners).max())) + 2
    left, top = math.floor(at[0]) - room, math.floor(at[1]) - room
    mask = np.zeros((2 * room * _FINER, 2 * room * _FINER), np.uint8)
    points = (corners + (at[0] - left, at[1] - top)) * _FINER - 0.5
    cv2.fillPoly(mask, [np.round(points * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    small = cv2.resize(mask, (2 * room, 2 * room), interpolation=cv2.INTER_AREA)
    lay(frame, _shares(small), colour, (left, top), share)


def _shares(mask: np.ndarray) -> Shares:
    return np.asarray(mask, np.float32) / np.float32(255)


def _soft(frame: Pixels, at: Floats, radius: float, colour: Colour, share: float) -> None:
    room = math.ceil(radius * 2.4) + 3
    left, top = math.floor(at[0]) - room, math.floor(at[1]) - room
    down, across = np.mgrid[0 : 2 * room, 0 : 2 * room].astype(np.float32) + 0.5
    away = np.hypot(across + left - at[0], down + top - radius * 0.2 - at[1])
    shade = np.exp(-((np.maximum(away - radius, 0) / (radius * 0.55)) ** 2))
    lay(frame, shade.astype(np.float32), colour, (left, top), share)
