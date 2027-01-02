"""A group's frames, drawn on the CPU from its pictures and its scene.

The pictures arrive in ordinary video's values: 8-bit, or for an HDR film signed whole numbers
(`picture_mix.OrdinaryRgb`), in which a frame is drawn before it gets the film's own. Behind the group
is a bright blur of its own photo, so no frame has a black or white part of its own. Each picture
is held a little larger than its place, never whole, and a frame in which nothing moves is drawn
once.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from functools import lru_cache

import cv2
import numpy as np

from immich_memories.processing.group_scene import Crop, Moment, Pose, Scene, Shadow
from immich_memories.processing.picture_mix import RGB_WHITE

__all__ = ["GroupPainter", "blurred_canvas", "group_frames"]

# The blur is made this small on its short side, and scaled up: nothing in it is finer.
_BLUR_SIDE = 54
_BLUR = 4.2
_BLUR_AGAIN = 12 / 1080
# It is made light enough to look at, and a little richer: mean and range of its lightness.
_MEAN = (60.0, 78.0)
_RANGE = (34.0, 93.0)
_FLATTER, _RICHER = 0.7, 1.15
# A little grain keeps bands out of it.
_GRAIN = 0.9
# How round a shadow's corners are, in shares of its width.
_SHADOW_ROUND = 0.06


def _white_of(picture: np.ndarray) -> int:
    return RGB_WHITE if picture.dtype == np.int16 else int(np.iinfo(picture.dtype).max)


def _dimmed(picture: np.ndarray, light: float) -> np.ndarray:
    return cv2.multiply(picture, (light,) * 4)


def blurred_canvas(picture: np.ndarray, canvas: tuple[int, int]) -> np.ndarray:
    """The picture over the whole canvas, out of focus, and never dark."""
    width, height = canvas
    rows, columns = picture.shape[:2]
    scale = max(width / columns, height / rows)
    across, down = min(columns, round(width / scale)), min(rows, round(height / scale))
    left, top = (columns - across) // 2, (rows - down) // 2
    small = _BLUR_SIDE / min(canvas)
    part = cv2.resize(
        picture[top : top + down, left : left + across],
        (round(width * small), round(height * small)),
        interpolation=cv2.INTER_AREA,
    )
    most = _white_of(picture)
    soft = cv2.GaussianBlur(
        part.astype(np.float32) / most, (0, 0), _BLUR, borderType=cv2.BORDER_REFLECT
    )
    # Lighter than white it stays itself: cut off channel by channel, sand turns green.
    soft = _lifted(soft / np.maximum(1, soft.max(axis=-1, keepdims=True)))
    large = cv2.resize(soft, canvas, interpolation=cv2.INTER_CUBIC)
    large = cv2.GaussianBlur(large, (0, 0), _BLUR_AGAIN * min(canvas))
    grain = np.random.default_rng(0).normal(0, _GRAIN / 255, (height, width, 1))
    return np.clip(np.rint((large + grain) * most), 0, most).astype(picture.dtype)


def _lifted(blur: np.ndarray) -> np.ndarray:
    lab = cv2.cvtColor(np.clip(blur, 0, 1), cv2.COLOR_RGB2LAB)
    light = lab[..., 0]
    mean = float(light.mean())
    lab[..., 0] = np.clip(max(_MEAN[0], min(_MEAN[1], mean)) + (light - mean) * _FLATTER, *_RANGE)
    lab[..., 1:] *= _RICHER
    return np.clip(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), 0, 1)


class GroupPainter:
    """Draws moments of one group. `backgrounds` are the scene's grounds in turn, the first one
    behind the whole group where there is no other, and `alone` is behind its photo when that has
    the screen to itself without filling it. `film` gives a drawn frame an HDR film's own values."""

    def __init__(
        self,
        canvas: tuple[int, int],
        pictures: Sequence[np.ndarray],
        backgrounds: Sequence[np.ndarray],
        alone: np.ndarray | None = None,
        *,
        film: Callable[[np.ndarray], np.ndarray] | None = None,
    ) -> None:
        self._film = film
        self._canvas = canvas
        self._pictures = [_smaller_ones(picture) for picture in pictures]
        self._backgrounds = backgrounds
        self._alone = backgrounds[0] if alone is None else alone

    def show(self, index: int, pixels: np.ndarray) -> None:
        """Advance a playing picture without changing its place on the wall."""
        self._pictures[index] = _smaller_ones(pixels)

    def frame(self, moment: Moment) -> np.ndarray:
        drawn = self._drawn(moment)
        return drawn if self._film is None else self._film(drawn)

    def _drawn(self, moment: Moment) -> np.ndarray:
        if moment.alone >= 1 and moment.photo is not None:
            return self._full_screen(moment.photo)
        frame = self._ground(moment.ground, moment.light)
        for pose in moment.poses[:-1]:
            self._paint(frame, pose)
        if moment.veil > 0:
            frame = cv2.addWeighted(frame, 1 - moment.veil, self._alone, moment.veil, 0)
        for pose in moment.poses[-1:]:
            self._paint(frame, pose)
        if moment.alone > 0 and moment.photo is not None:
            photo = self._full_screen(moment.photo)
            frame = cv2.addWeighted(frame, 1 - moment.alone, photo, moment.alone, 0)
        return frame

    def _ground(self, at: float, light: float) -> np.ndarray:
        number = min(len(self._backgrounds) - 1, max(0, int(at)))
        frame, share = self._backgrounds[number], at - number
        if share > 1e-6 and number + 1 < len(self._backgrounds):
            following = self._backgrounds[number + 1]
            return cv2.addWeighted(frame, (1 - share) * light, following, share * light, 0)
        return _dimmed(frame, light) if light < 1 else frame.copy()

    def _full_screen(self, photo: Pose) -> np.ndarray:
        frame = self._alone.copy()
        self._paint(frame, photo)
        return frame

    def _paint(self, frame: np.ndarray, pose: Pose) -> None:
        if pose.shadow is not None and pose.shadow.dark * pose.presence > 0:
            self._shade(frame, pose, pose.shadow)
        box = _box(pose, self._canvas, 1.0)
        if box is None:
            return
        left, top, right, bottom = box
        size = (right - left, bottom - top)
        source = self._sampled(pose)
        drawn = cv2.warpAffine(
            source,
            _picture_to_box(pose, source.shape, (left, top)),
            size,
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        if pose.border > 0 and pose.framed > 0:
            self._edge(drawn, pose, (left, top))
        if pose.light < 1:
            drawn = _dimmed(drawn, pose.light)
        part = frame[top:bottom, left:right]
        if pose.radius <= 0 and pose.presence >= 1 and _covers(pose, box):
            part[:] = drawn
            return
        shape = _rounded_shape(
            max(2, round(pose.width)), max(2, round(pose.height)), round(pose.radius)
        )
        cover = cv2.warpAffine(shape, _shape_to_box(pose, shape.shape, (left, top)), size)
        _mix(part, drawn, cover, pose.presence)

    def _edge(self, drawn: np.ndarray, pose: Pose, origin: tuple[int, int]) -> None:
        """Lay the white edge over the outer part of a drawn picture."""
        inner = replace(
            pose, width=pose.width - 2 * pose.border, height=pose.height - 2 * pose.border
        )
        shape = _rounded_shape(
            max(2, round(inner.width)),
            max(2, round(inner.height)),
            max(1, round(pose.radius - pose.border)),
        )
        size = (drawn.shape[1], drawn.shape[0])
        outside = 255 - cv2.warpAffine(shape, _shape_to_box(inner, shape.shape, origin), size)
        white = np.full_like(drawn, _white_of(drawn))
        _mix(drawn, white, outside, pose.framed)

    def _shade(self, frame: np.ndarray, pose: Pose, shadow: Shadow) -> None:
        box = _box(pose, self._canvas, 4 * shadow.blur + max(abs(shadow.x), abs(shadow.y)))
        if box is None:
            return
        left, top, right, bottom = box
        # Drawn at a quarter of its size: it is soft anyway.
        shape, pad = _soft_shape(
            max(2, round(pose.width / 4)), max(2, round(pose.height / 4)), round(shadow.blur / 4, 1)
        )
        cover = cv2.warpAffine(
            shape,
            _shape_to_box(
                pose,
                (shape.shape[0] - 2 * pad, shape.shape[1] - 2 * pad),
                (left - shadow.x, top - shadow.y),
                pad,
            ),
            (right - left, bottom - top),
        )
        part = frame[top:bottom, left:right]
        most = np.iinfo(part.dtype).max
        dark = shadow.dark * min(1.0, pose.presence)
        # In whole numbers of the frame's own depth: several times faster than in fractions.
        shades = np.rint(most * (1.0 - dark * np.arange(256) / 255.0)).astype(part.dtype)
        shade = shades[np.asarray(cover, np.uint8)]
        part[:] = cv2.multiply(part, cv2.merge([shade] * 3), scale=1.0 / most)

    def _sampled(self, pose: Pose) -> np.ndarray:
        """The picture at the smallest of its sizes that still has a pixel for each one drawn."""
        sizes = self._pictures[pose.index]
        wanted = pose.width / pose.crop.width
        return next((s for s in reversed(sizes) if s.shape[1] >= wanted * 0.98), sizes[0])


def _smaller_ones(picture: np.ndarray) -> list[np.ndarray]:
    """The picture and its halves, for sampling it small without a shimmer."""
    sizes = [picture]
    while min(sizes[-1].shape[:2]) > 96:
        rows, columns = sizes[-1].shape[:2]
        half = (max(1, round(columns / 2)), max(1, round(rows / 2)))
        sizes.append(cv2.resize(sizes[-1], half, interpolation=cv2.INTER_AREA))
    return sizes


def _box(pose: Pose, canvas: tuple[int, int], more: float) -> tuple[int, int, int, int] | None:
    """The part of the canvas a picture touches, `more` pixels around it included."""
    angle = math.radians(pose.angle)
    cos, sin = abs(math.cos(angle)), abs(math.sin(angle))
    half_w = (pose.width * cos + pose.height * sin) / 2 + more
    half_h = (pose.width * sin + pose.height * cos) / 2 + more
    left, right = max(0, math.floor(pose.x - half_w)), min(canvas[0], math.ceil(pose.x + half_w))
    top, bottom = max(0, math.floor(pose.y - half_h)), min(canvas[1], math.ceil(pose.y + half_h))
    return (left, top, right, bottom) if right > left and bottom > top else None


def _covers(pose: Pose, box: tuple[int, int, int, int]) -> bool:
    """Whether an upright picture fills its whole box, edges included."""
    left, top, right, bottom = box
    return (
        abs(pose.angle) < 1e-6
        and pose.x - pose.width / 2 <= left + 0.01
        and pose.x + pose.width / 2 >= right - 0.01
        and pose.y - pose.height / 2 <= top + 0.01
        and pose.y + pose.height / 2 >= bottom - 0.01
    )


def _turned(
    pose: Pose, origin: tuple[float, float], scale: tuple[float, float], middle: tuple[float, float]
) -> np.ndarray:
    """From a flat image, around its `middle`, to the pose's place seen from `origin`.

    Pixel centres are at whole numbers for OpenCV, half a pixel off our coordinates.
    """
    angle = math.radians(pose.angle)
    cos, sin = math.cos(angle), math.sin(angle)
    a, b = cos * scale[0], -sin * scale[1]
    c, d = sin * scale[0], cos * scale[1]
    mx, my = middle[0] - 0.5, middle[1] - 0.5
    x, y = pose.x - origin[0] - 0.5, pose.y - origin[1] - 0.5
    return np.array([[a, b, x - a * mx - b * my], [c, d, y - c * mx - d * my]], dtype=np.float64)


def _picture_to_box(pose: Pose, shape: tuple[int, ...], origin: tuple[float, float]) -> np.ndarray:
    rows, columns = shape[:2]
    crop: Crop = pose.crop
    scale = (pose.width / (crop.width * columns), pose.height / (crop.height * rows))
    return _turned(pose, origin, scale, (crop.x * columns, crop.y * rows))


def _shape_to_box(
    pose: Pose, shape: tuple[int, ...], origin: tuple[float, float], pad: int = 0
) -> np.ndarray:
    rows, columns = shape[:2]
    scale = (pose.width / columns, pose.height / rows)
    return _turned(pose, origin, scale, (columns / 2 + pad, rows / 2 + pad))


@lru_cache(maxsize=64)
def _rounded_shape(width: int, height: int, radius: int) -> np.ndarray:
    """A white rounded rectangle on nothing, to the very edge of its image."""
    radius = min(radius, width // 2, height // 2)
    shape = np.full((height, width), 255, np.uint8)
    if radius > 0:
        near = np.arange(radius, dtype=np.float32) + 0.5
        away = np.hypot(radius - near[None, :], radius - near[:, None])
        corner = (np.clip(radius - away + 0.5, 0, 1) * 255).astype(np.uint8)
        shape[:radius, :radius] = corner
        shape[:radius, width - radius :] = corner[:, ::-1]
        shape[height - radius :, :radius] = corner[::-1]
        shape[height - radius :, width - radius :] = corner[::-1, ::-1]
    return shape


@lru_cache(maxsize=64)
def _soft_shape(width: int, height: int, sigma: float) -> tuple[np.ndarray, int]:
    """A blurred rounded rectangle and the room left around it for its blur."""
    pad = math.ceil(3 * sigma)
    shape = cv2.copyMakeBorder(
        _rounded_shape(width, height, round(_SHADOW_ROUND * width)),
        pad,
        pad,
        pad,
        pad,
        cv2.BORDER_CONSTANT,
        value=0,
    )
    return cv2.GaussianBlur(shape, (0, 0), sigmaX=max(0.3, sigma)), pad


def _mix(part: np.ndarray, drawn: np.ndarray, cover: np.ndarray, presence: float) -> None:
    """Lay `drawn` over `part` where it covers it; only the edges need a real mix."""
    if presence >= 1:
        cv2.copyTo(drawn, (cover == 255).astype(np.uint8), part)
        rows, columns = np.nonzero((cover > 0) & (cover < 255))
        share = cover[rows, columns, None].astype(np.float32) / 255.0
        under, over = part[rows, columns], drawn[rows, columns]
        part[rows, columns] = np.rint(under + (over.astype(np.float32) - under) * share)
        return
    share = cover[..., None].astype(np.float32) * (presence / 255.0)
    part[:] = np.rint(part + (drawn.astype(np.float32) - part) * share)


def group_frames(
    painter: GroupPainter,
    scene: Scene,
    fps: int,
    frames: int,
    playing: Mapping[int, Iterator[np.ndarray]] | None = None,
) -> Iterator[np.ndarray]:
    """The group's frames in turn; one that shows the same as the last is not drawn again."""
    last: tuple[Moment, np.ndarray] | None = None
    for number in range(frames):
        moment = scene.at(number / fps)
        if playing:
            for index, stream in playing.items():
                painter.show(index, next(stream))
        if playing or last is None or last[0] != moment:
            last = moment, painter.frame(moment)
        yield last[1]
