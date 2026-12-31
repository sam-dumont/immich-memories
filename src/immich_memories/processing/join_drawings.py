"""How each of the film's own joins is drawn, frame by frame.

A join stands on a straight cut. Both shots play on past it while the join shows, `SPANS` says
for how long, and the cut itself stays where it was, on the beat.

Everything is drawn on the decoded planes, so SDR and HDR take the same way through.
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping
from typing import Any

import cv2
import numpy as np

from immich_memories.processing.group_leans import swung
from immich_memories.processing.join_canvas import Canvas, covering, store, wash_colours
from immich_memories.processing.join_geometry import CARD_WIDTH
from immich_memories.processing.join_motion import (
    Move,
    between,
    eased_both,
    seeded_curve,
    share_of,
)

__all__ = [
    "SPANS",
    "ColourShape",
    "Inset",
    "JoinDrawing",
    "Punch",
    "SmallPicture",
    "Whip",
]

_HALF_LUMA = 2


class JoinDrawing:
    """Draws one join. `draw` gets the frame's place as thirtieths of a second from the cut."""

    def __init__(self, canvas: Canvas, options: Mapping[str, Any]) -> None:
        self.canvas = canvas
        self.options = options

    def draw(self, before: np.ndarray, after: np.ndarray, at: float, out: np.ndarray) -> np.ndarray:
        """The frame: written into `out`, or one of the two shots' own."""
        raise NotImplementedError


class Whip(JoinDrawing):
    """The camera swings from one picture to the next, on the side the last swing didn't take."""

    def __init__(self, canvas: Canvas, options: Mapping[str, Any]) -> None:
        super().__init__(canvas, options)
        self._side = -1 if options.get("side", 1) < 0 else 1
        self._slant = math.tan(math.radians(float(options.get("slant", 0.0))))

    @staticmethod
    def _way(at: float) -> float:
        return eased_both(share_of(at, -6, 6))

    def draw(self, before, after, at, out):
        way = self._way(at)
        if way <= 0 or way >= 1:
            return before if way <= 0 else after
        speed = abs(self._way(at + 0.5) - self._way(at - 0.5))
        for a, b, target in zip(*map(self.canvas.planes, (before, after, out)), strict=True):
            if self._slant:
                a, b = (_slanted(plane, self._slant) for plane in (a, b))
            drawn = self._swung(a, b, way, speed)
            target[:] = _slanted(drawn, -self._slant) if self._slant else drawn
        return out

    def _swung(self, a: np.ndarray, b: np.ndarray, way: float, speed: float) -> np.ndarray:
        height, width = a.shape[:2]
        smear = int(speed * width * 0.85) | 1
        # WHY: the last of the outgoing picture gives way to the new one mirrored, or a dark side
        # of it would still stand at the edge of the screen when the movement stops.
        mirrored = share_of(way, 0.5, 0.85)
        if mirrored > 0:
            a = cv2.addWeighted(a, 1 - mirrored, b[:, ::-1], mirrored, 0)
        strip = np.hstack([a, b] if self._side > 0 else [b, a])
        left = (way if self._side > 0 else 1 - way) * width
        self._melt(strip, width, min(smear // 2, width // 3))
        # The blur reads past the edge of the screen, so no line shows there either.
        margin = smear // 2 + 2 if smear > 2 else 0
        shift = np.array([[1, 0, margin - left], [0, 1, 0]], np.float32)
        shown = cv2.warpAffine(
            strip, shift, (width + 2 * margin, height), borderMode=cv2.BORDER_REPLICATE
        )
        return cv2.blur(shown, (smear, 1))[:, margin : margin + width] if margin else shown

    def _melt(self, strip: np.ndarray, width: int, reach: int) -> None:
        """The two pictures run into each other as wide as the blur is: no line where they meet."""
        if reach <= 8 * width / self.canvas.frame_units[0]:
            return
        fade = np.linspace(0.5, 0, reach, dtype=np.float32).reshape(1, -1, *[1] * (strip.ndim - 2))
        left = strip[:, width - reach : width].astype(np.float32)
        right = strip[:, width : width + reach].astype(np.float32)
        store(right * (1 - fade) + left[:, ::-1] * fade, strip[:, width : width + reach])
        fade = fade[:, ::-1]
        store(left * (1 - fade) + right[:, ::-1] * fade, strip[:, width - reach : width])


class Punch(JoinDrawing):
    """The camera dives into the picture and comes out of the next one."""

    _SAMPLES = 12

    def draw(self, before, after, at, out):
        if at < 0:
            near = share_of(at, -7, 0) ** 2
            frame, zoom, streak = before, 1 + 0.9 * near, 0.3 * near
        else:
            near = (1 - share_of(at, 0, 10)) ** 3
            frame, zoom, streak = after, 1 + 0.35 * near, 0.22 * near
        if near <= 0:
            return frame
        centre = tuple(self.options.get("centre", (0.5, 0.5)))
        turn = float(self.options.get("turn", 0.0)) * near * (1 if at < 0 else -1)
        for plane, target in zip(*map(self.canvas.planes, (frame, out)), strict=True):
            if streak < 0.01:
                target[:] = _zoomed(plane, zoom, centre, turn)
                continue
            gathered = np.zeros(plane.shape, np.float32)
            for n in range(self._SAMPLES):
                deeper = max(1.0, zoom * (1 + streak * (n / (self._SAMPLES - 1) - 0.5)))
                cv2.add(
                    gathered,
                    _zoomed(plane, deeper, centre, turn),
                    gathered,
                    dtype=cv2.CV_32F,
                )
            store(gathered / self._SAMPLES, target)
        return out


class ColourShape(JoinDrawing):
    """The next picture opens in a soft shape, inside two bands of its own colours. Where it
    opens, its outline, how it turns and how fast it grows are the seed's."""

    def __init__(self, canvas: Canvas, options: Mapping[str, Any]) -> None:
        super().__init__(canvas, options)
        x, y = options["at"]
        across = np.arange(0, canvas.width, _HALF_LUMA, dtype=np.float32) / canvas.scale - x
        down = np.arange(0, canvas.height, _HALF_LUMA, dtype=np.float32)[:, None] / canvas.scale - y
        self._far = np.hypot(across, down)
        self._angle = np.arctan2(down, across)
        self._furthest = float(self._far.max())
        rng = random.Random(options["seed"])
        self._waves = [
            (rng.choice(counts), rng.uniform(*depths), rng.uniform(0, 6.3))
            for counts, depths in (
                ((2, 3), (0.35, 0.6)),
                ((3, 4), (0.3, 0.5)),
                ((4, 5, 6), (0.12, 0.28)),
            )
        ]
        self._turning = rng.choice((-1, 1)) * rng.uniform(0.03, 0.065)
        self._opens, self._open = -rng.uniform(4, 8), rng.uniform(22, 28)
        self._power, self._lag = rng.uniform(1.5, 2.0), rng.uniform(0.7, 1.3)
        self._bands: list[list[np.ndarray]] | None = None

    def draw(self, before, after, at, out):
        if self._bands is None:
            self._bands = wash_colours(after, self.canvas)
        grown = share_of(at, self._opens, self._open)
        if grown <= 0:
            return before
        size = self._furthest * 1.26 * grown**self._power * (1 - 0.35 * grown) / 0.65
        phase, settled = at * self._turning, min(1.0, grown * 7)
        band = self._lag * (10 + 0.09 * size) * settled
        upper, lower = self._bands
        masks = [
            self._inside(size + 2 * band, phase + 0.24),
            self._inside(size + band, phase + 0.12),
            self._inside(size - 6, phase),
        ]
        planes = zip(*map(self.canvas.planes, (before, after, out)), strict=True)
        for n, (a, b, target) in enumerate(planes):
            shown = a.astype(np.float32)
            for mask, over in zip(masks, (upper[n], lower[n], b), strict=True):
                shown += (over - shown) * covering(mask, a)
            store(shown, target)
        return out

    def _inside(self, size: float, phase: float) -> np.ndarray:
        """How much of each pixel lies in the shape, at the frame's own size."""
        wave = sum(
            deep * np.sin(count * self._angle + (1 + 0.3 * n) * phase + start)
            for n, (count, deep, start) in enumerate(self._waves)
        )
        edge = np.float32(size) * (1 + np.float32(0.15) * wave) - self._far
        whole = (self.canvas.width, self.canvas.height)
        edge = cv2.resize(edge.astype(np.float32), whole, interpolation=cv2.INTER_LINEAR)
        return np.clip(edge * self.canvas.scale + 0.5, 0, 1)


class SmallPicture(JoinDrawing):
    """A join that shows one of its two shots small, at any place, size and lean."""

    def card(
        self, at: tuple[float, float], width: float, lean: float, radius: float, shrink: int = 1
    ) -> np.ndarray:
        """How much of each pixel the small picture covers; 1 / `shrink` of the frame's size."""
        canvas = self.canvas
        scale = canvas.scale / shrink
        wide, high = canvas.frame_units
        turn = math.radians(lean)
        shape = (canvas.height // shrink, canvas.width // shrink)
        across = (np.arange(shape[1], dtype=np.float32) + 0.5) / scale - at[0]
        down = (np.arange(shape[0], dtype=np.float32)[:, None] + 0.5) / scale - at[1]
        along = np.abs(across * math.cos(turn) + down * math.sin(turn))
        over = np.abs(down * math.cos(turn) - across * math.sin(turn))
        past_x = along - (width / 2 - radius)
        past_y = over - (width * high / wide / 2 - radius)
        outside = np.hypot(np.maximum(past_x, 0), np.maximum(past_y, 0))
        inside = radius - outside - np.minimum(np.maximum(past_x, past_y), 0)
        return np.clip(inside * np.float32(scale) + 0.5, 0, 1).astype(np.float32)

    def shadow(self, at: tuple[float, float], width: float, lean: float) -> np.ndarray:
        wide, _ = self.canvas.frame_units
        soft = 2 * width / wide
        # Soft enough that a small copy shows no less.
        shrink = 4
        mask = self.card(at, width, lean, 30 * soft, shrink)
        blur = 34 * soft * self.canvas.scale / shrink
        return 0.55 * cv2.GaussianBlur(mask, (0, 0), blur, borderType=cv2.BORDER_REPLICATE)

    def placed(
        self, plane: np.ndarray, at: tuple[float, float], size: float, lean: float
    ) -> np.ndarray:
        """A plane drawn smaller and leaning. Between two halved copies of it, so fine detail
        doesn't shimmer while it grows."""
        halvings = max(0.0, -math.log2(size))
        level, part = int(halvings), halvings % 1
        copy = plane
        for _ in range(level):
            copy = _halved(copy)
        drawn = self._drawn(copy, plane, at, size, lean)
        if part <= 0.02:
            return drawn
        smaller = self._drawn(_halved(copy), plane, at, size, lean)
        return cv2.addWeighted(drawn, 1 - part, smaller, part, 0)

    def _drawn(
        self,
        copy: np.ndarray,
        plane: np.ndarray,
        at: tuple[float, float],
        size: float,
        lean: float,
    ) -> np.ndarray:
        height, width = plane.shape[:2]
        rows, columns = copy.shape[:2]
        scale = self.canvas.scale * width / self.canvas.width
        by_x, by_y = size * width / columns, size * height / rows
        cos, sin = math.cos(math.radians(lean)), math.sin(math.radians(lean))
        turn = np.array([[cos * by_x, -sin * by_y, 0], [sin * by_x, cos * by_y, 0]])
        middle = np.array([(columns - 1) / 2, (rows - 1) / 2])
        turn[:, 2] = np.array(at) * scale - 0.5 - turn[:, :2] @ middle
        return cv2.warpAffine(copy, turn, (width, height), borderMode=cv2.BORDER_REPLICATE)


class Inset(SmallPicture):
    """The next picture comes in small, leaning, and grows until it is the shot."""

    def __init__(self, canvas: Canvas, options: Mapping[str, Any]) -> None:
        super().__init__(canvas, options)
        self._at = tuple(options["at"])
        self._lean = float(options["tilt"])
        rng = random.Random(options["seed"])
        start = -45 + rng.uniform(0, 3)
        self._arrives = Move(start, start + rng.uniform(13, 17), seeded_curve(rng, 0.07))
        self._grows = seeded_curve(rng, 0.0)
        self._growing = rng.uniform(17, 21)
        self._from = rng.uniform(24, 60) * rng.choice((-1, 1))

    def draw(self, before, after, at, out):
        if at <= self._arrives.start:
            return before
        here = self._arrives(at)
        grown = self._grows(share_of(at, -self._growing, 0))
        wide, high = self.canvas.frame_units
        width = between(CARD_WIDTH * wide * (0.62 + 0.38 * here), wide, grown)
        x = between(self._at[0], wide / 2, grown)
        y = between(self._at[1] + (1 - here) * self._from, high / 2, grown)
        lean = between(swung(self._lean, here), 0, grown)
        seen = min(1.0, here * 2.2)
        dark = 1 - 0.2 * min(1.0, here)
        card = self.card((x, y), width, lean, 84 * width / wide) * seen
        shadow = self.shadow((x, y + 20), width, lean) * (1 - grown) * seen
        # The last steps go over to the shot itself: its corners are square.
        done = max(0.0, (grown - 0.97) / 0.03)
        planes = map(self.canvas.planes, (after, out))
        for behind, b, target in zip(
            self.canvas.darkened(before, dark, shadow), *planes, strict=True
        ):
            small = self.placed(b, (x, y), width / wide, lean)
            shown = behind + (small - behind) * covering(card, b)
            store(shown + (b - shown) * done if done else shown, target)
        return out


# Thirtieths of a second each shows before the cut and after it.
SPANS: Mapping[type[JoinDrawing], tuple[int, int]] = {
    Whip: (6, 7),
    Punch: (7, 10),
    ColourShape: (8, 28),
    Inset: (45, 0),
}


def _halved(plane: np.ndarray) -> np.ndarray:
    size = (max(1, plane.shape[1] // 2), max(1, plane.shape[0] // 2))
    return cv2.resize(plane, size, interpolation=cv2.INTER_AREA)


def _slanted(plane: np.ndarray, slant: float) -> np.ndarray:
    """The plane with its columns moved, so that a level swing across it runs on a slant."""
    height, width = plane.shape[:2]
    move = np.array([[1, 0, 0], [-slant, 1, slant * width / 2]], np.float32)
    return cv2.warpAffine(plane, move, (width, height), borderMode=cv2.BORDER_REFLECT)


def _zoomed(plane: np.ndarray, zoom: float, centre: tuple[float, ...], turn: float) -> np.ndarray:
    height, width = plane.shape[:2]
    move = cv2.getRotationMatrix2D((centre[0] * width, centre[1] * height), turn, zoom)
    return cv2.warpAffine(plane, move, (width, height), borderMode=cv2.BORDER_REFLECT)
