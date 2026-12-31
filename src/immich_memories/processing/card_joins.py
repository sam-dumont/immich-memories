"""How a shot goes into a card that lies over the film's pictures, and how the next comes out.

The card itself is the blur of the two shots beside it, still playing (`picture_cards`), with its
words standing still. The shot before it goes out of focus and darker until it is that blur; the
shot after it comes back into focus as the words go. The cut stays where it was, on the beat.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

import cv2
import numpy as np

from immich_memories.processing.film_light import nits_of
from immich_memories.processing.join_canvas import Canvas, covering, store
from immich_memories.processing.join_drawings import JoinDrawing
from immich_memories.processing.join_motion import share_of
from immich_memories.processing.join_policy import PICTURES_CHANGE
from immich_memories.processing.soft_focus import DARKER, SOFTEST, soft_and_dark

__all__ = [
    "CARD_SPANS",
    "LIGHTEST",
    "IntoCard",
    "OutOfCard",
    "OutOfTitle",
    "StandingWords",
    "card_frames",
    "change_of_pictures",
    "seen_behind",
]

# Red and blue in luma, as `join_canvas` has them: BT.709 for SDR, BT.2020 for HDR.
_RED_BLUE = {8: (0.2126, 0.0722), 10: (0.2627, 0.0593)}
# The lightest tenth of what lies behind the words says how light it is there: a few letters over a
# bright sky have to be read too.
LIGHTEST = 90


def _eased(at: float, start: float, end: float) -> float:
    way = share_of(at, start, end)
    return way * way * (3 - 2 * way)


class StandingWords:
    """A card's words, to lay over a moving picture: a plate of 8-bit RGBA and its top left corner
    in the frame."""

    def __init__(self, plate: np.ndarray, corner: tuple[int, int]) -> None:
        self._plate, (self._left, self._top) = plate, corner

    def light_behind(
        self, pictures: Iterable[np.ndarray], size: tuple[int, int], transfer: str
    ) -> float:
        """How light the pictures of an HDR film get behind the words, in nits, at their lightest
        moment. They are float RGB in the film's transfer, and smaller than its frame of `size`."""
        red, blue = _RED_BLUE[10]
        weights = np.array([red, 1 - red - blue, blue])
        ends = (self._left + self._plate.shape[1], self._top + self._plate.shape[0])
        lightest = 0.0
        for picture in pictures:
            across, down = (
                own / whole for own, whole in zip(picture.shape[1::-1], size, strict=True)
            )
            left, top = max(0, int(self._left * across)), max(0, int(self._top * down))
            right, bottom = math.ceil(ends[0] * across), math.ceil(ends[1] * down)
            light = nits_of(picture[top:bottom, left:right], transfer) @ weights
            lightest = max(lightest, float(np.percentile(light, LIGHTEST)))
        return lightest

    def on(self, canvas: Canvas) -> list[tuple[np.ndarray, np.ndarray]]:
        """For each plane of the film's frame, how much the words cover and what they add."""
        whole = np.zeros((canvas.height, canvas.width, 4), np.float32)
        height, width = self._plate.shape[:2]
        whole[self._top : self._top + height, self._left : self._left + width] = (
            self._plate[: canvas.height - self._top, : canvas.width - self._left] / 255.0
        )
        cover = whole[..., 3]
        rgb = whole[..., :3] * cover[..., None]
        flat = np.zeros(canvas.width * canvas.height * 3 // 2, np.uint8)
        frame = flat if canvas.transfer is None else flat.astype(np.uint16)
        planes = canvas.planes(frame)
        return [
            (at_size, colour + at_size * black)
            for at_size, colour, black in zip(
                (covering(cover, plane) for plane in planes),
                _in_planes(rgb, planes),
                canvas.black(frame),
                strict=True,
            )
        ]


def _in_planes(rgb: np.ndarray, planes: list[np.ndarray]) -> list[np.ndarray]:
    """Colours (0 to 1) in the units of a film's 4:2:0 planes, black left out."""
    bits = 8 if planes[0].dtype == np.uint8 else 10
    semi_planar = len(planes) == 2
    unit = (1 << (bits - 8)) * (64 if semi_planar and bits == 10 else 1)
    red, blue = _RED_BLUE[bits]
    luma = red * rgb[..., 0] + (1 - red - blue) * rgb[..., 1] + blue * rgb[..., 2]
    chroma = np.stack(
        [(rgb[..., 2] - luma) / (2 - 2 * blue), (rgb[..., 0] - luma) / (2 - 2 * red)], axis=-1
    )
    size = (luma.shape[1] // 2, luma.shape[0] // 2)
    chroma = cv2.resize(chroma, size, interpolation=cv2.INTER_AREA) * 224 * unit
    colours = [chroma] if semi_planar else [chroma[..., 0], chroma[..., 1]]
    return [luma * 219 * unit, *colours]


class _BesideACard(JoinDrawing):
    def __init__(self, canvas: Canvas, options: Mapping[str, Any]) -> None:
        super().__init__(canvas, options)
        self._words = options["words"].on(canvas)

    def _soften(self, shot: np.ndarray, out: np.ndarray, soft: float, dark: float) -> None:
        canvas = self.canvas
        soft_and_dark(
            shot, out, (canvas.width, canvas.height), SOFTEST * soft, DARKER * dark,
            canvas.transfer, canvas.semi_planar,
        )  # fmt: skip

    def _lay_words(self, out: np.ndarray, share: float) -> None:
        if share <= 0:
            return
        for plane, (cover, colour) in zip(self.canvas.planes(out), self._words, strict=True):
            store(plane * (1 - share * cover) + share * colour, plane)


class IntoCard(_BesideACard):
    """The shot goes out of focus over the last half second before its card, and plays on there."""

    _THERE = 7

    def draw(self, before, after, at, out):
        self._soften(before, out, _eased(at, -16, 2), _eased(at, -16, 4))
        self._lay_words(out, _eased(at, -6, self._THERE))
        # WHY: the card is a film file, a shade off what is drawn here; a step would show.
        card = _eased(at, 0, self._THERE)
        if card > 0:
            cv2.addWeighted(out, 1 - card, after, card, 0.0, dst=out)
        return out


class OutOfCard(_BesideACard):
    """The next shot comes into focus over the card's last half second, once the words go."""

    _CLEARS = 16

    def draw(self, before, after, at, out):
        soft = 1 - _eased(at, -self._CLEARS, 0)
        self._soften(after, out, soft, soft)
        self._lay_words(out, 1 - _eased(at, -self._CLEARS - 6, -6))
        # WHY: the card is a film file, a shade off what is drawn here; a step would show.
        card = 1 - _eased(at, -self._CLEARS - 6, -self._CLEARS)
        if card > 0:
            cv2.addWeighted(out, 1 - card, before, card, 0.0, dst=out)
        return out


class OutOfTitle(OutOfCard):
    """The same out of the film's title, which takes a little longer."""

    _CLEARS = 24


# Thirtieths of a second each shows before the cut and after it, as `join_drawings.SPANS`.
CARD_SPANS: dict[type[JoinDrawing], tuple[int, int]] = {
    IntoCard: (16, 7),
    OutOfCard: (22, 0),
    OutOfTitle: (30, 0),
}


def seen_behind(seconds: float, fps: float) -> tuple[int, int]:
    """How many frames of a card of this length show the shot before it, and the one after it."""
    frames = card_frames(seconds, fps)
    start, end = (share * frames for share in PICTURES_CHANGE)
    return math.ceil(end), frames - math.floor(start)


def card_frames(seconds: float, fps: float) -> int:
    return math.ceil(seconds * fps - 1e-6)


def change_of_pictures(frame: int, frames: int) -> float:
    """How far the first shot's blur has turned into the second one's at a frame of the card."""
    start, end = (share * frames for share in PICTURES_CHANGE)
    return _eased(frame, start, end)
