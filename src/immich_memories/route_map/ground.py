"""What lies under a route: satellite pictures, or paper with contours from the track itself."""

from __future__ import annotations

import logging
import math
import threading
from collections.abc import Iterable, Sequence
from typing import Protocol

import cv2
import numpy as np
from numpy.typing import NDArray

from immich_memories.route_map.camera import Camera
from immich_memories.route_map.course import Course, Plane, box_around
from immich_memories.route_map.ink import Mask, Pixels, blended, lay
from immich_memories.titles.map_animation import SATELLITE_URL
from immich_memories.titles.map_tiles import CachedStaticMap
from immich_memories.tracks.line import Floats

logger = logging.getLogger(__name__)

_TILE = 256
_ZOOMS = (3, 17)
_HAZE = np.array([222, 226, 230], np.float32)
_SKY = np.array([150, 186, 216], np.float32)
_PAPER = np.array([243, 236, 219], np.float32)
_CONTOUR = (176, 138, 96)


class Ground(Protocol):
    """The picture under everything else, for any camera."""

    # Whether it is light all over, so that ink on it has to be dark.
    pale: bool
    credit: str

    def seen(self, camera: Camera, width: int) -> Pixels: ...


class Satellite:
    """Tiles from the provider the app's trip maps use, for flat and tilted cameras alike."""

    pale = False
    credit = "Imagery © Esri, Maxar, Earthstar Geographics"

    def __init__(self, plane: Plane) -> None:
        self._plane = plane
        self._tiles = threading.Lock()
        # A little brighter in the shadows: forests come out nearly black otherwise.
        self._lighter = np.clip(262 * (np.arange(256) / 255) ** 0.8, 0, 255).astype(np.uint8)

    def reaches(self, cameras: Iterable[Camera], width: int) -> bool:
        """Whether the pictures for these views can be had."""
        try:
            for camera in cameras:
                self.seen(camera, width)
        except Exception as error:  # noqa: BLE001
            # WHY so broad: a third-party HTTP client and a decoder. No detail, it names places.
            logger.warning("No satellite pictures for a route map: %s", type(error).__name__)
            return False
        return True

    def seen(self, camera: Camera, width: int) -> Pixels:
        levels = np.log2(self._plane.world / _TILE / camera.scales)
        levels = np.clip(levels, *_ZOOMS)
        view = np.zeros((len(levels), width, 3), np.uint8)
        # Each row lies between two zoom levels, and shows as much of each as it is near to it.
        lower = np.floor(levels).astype(int)
        lower[camera.haze >= 0.995] = -1
        for zoom in np.unique(lower[lower >= 0]).tolist():
            rows = np.flatnonzero(lower == zoom)
            first, after = int(rows[0]), int(rows[-1]) + 1
            finer = np.where(lower[first:after] == zoom, levels[first:after] - zoom, 0)
            part = self._warped(camera, zoom, width, first, after)
            if finer.max() > 0:
                closer = self._warped(camera, zoom + 1, width, first, after)
                part = blended(part, closer, finer[:, None])
            view[rows] = part[rows - first]
        lit = np.asarray(cv2.LUT(view, self._lighter), np.uint8)
        return _in_haze(lit, camera.haze) if camera.haze.any() else lit

    def _warped(self, camera: Camera, zoom: int, width: int, first: int, after: int) -> Pixels:
        """One zoom level seen by the camera, for the rows from `first` up to `after`."""
        back = np.linalg.inv(camera.matrix)
        corners = np.array([[u, v, 1.0] for u in (0, width) for v in (first, after)]) @ back.T
        ground = corners[:, :2] / corners[:, 2:]
        size = _TILE * 2**zoom
        metres = self._plane.world / size
        middle = np.array([self._plane.x0, self._plane.y0]) * size
        low = np.floor(ground.min(axis=0) / metres + middle).astype(int) - 2
        # An even size around a whole pixel: the tiles then never shift by half of one.
        half = (np.ceil(ground.max(axis=0) / metres + middle).astype(int) + 2 - low + 1) // 2
        window = self._window(zoom, low + half, half)
        to_window = np.array(
            [
                [1 / metres, 0, middle[0] - low[0] - 0.5],
                [0, 1 / metres, middle[1] - low[1] - 0.5],
                [0, 0, 1.0],
            ]
        )
        from_pixels = np.array([[1, 0, 0.5], [0, 1, first + 0.5], [0, 0, 1.0]])
        return cv2.warpPerspective(  # type: ignore[return-value]
            window,
            to_window @ back @ from_pixels,
            (width, after - first),
            flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
            borderMode=cv2.BORDER_REPLICATE,
        )

    def _window(self, zoom: int, middle: NDArray[np.int_], half: NDArray[np.int_]) -> Pixels:
        size = _TILE * 2**zoom
        longitude = float(middle[0]) / size * 360 - 180
        latitude = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * float(middle[1]) / size))))
        drawn = CachedStaticMap(int(half[0]) * 2, int(half[1]) * 2, url_template=SATELLITE_URL)
        # WHY the lock: frames are drawn side by side, and the tile cache serves one at a time.
        with self._tiles:
            return np.asarray(drawn.render(zoom=zoom, center=[longitude, latitude]).convert("RGB"))


def _in_haze(view: Pixels, haze: Floats) -> Pixels:
    down = np.clip(np.linspace(0, 1, len(haze)) * 2.4, 0, 1)[:, None].astype(np.float32)
    sky = (_SKY * (1 - down) + _HAZE * down + 0.5).astype(np.uint8)
    reach = int(np.flatnonzero(haze > 0)[-1]) + 1
    above = np.repeat(sky[:reach, None], view.shape[1], axis=1)
    view[:reach] = blended(view[:reach], above, haze[:reach, None])
    return view


class Paper:
    """A drawn map without any download: contours around the heights the track went over.

    The heights are known on the track alone. They fade to its mean away from it, so the lines
    say how the way went up and down, and claim nothing about the country around.
    """

    pale = True
    credit = ""

    def __init__(self, courses: Sequence[Course], *, cells: int = 360) -> None:
        x0, y0, x1, y1 = box_around(courses)
        around = 0.6 * max(x1 - x0, y1 - y0, 1000.0)
        self._cell = (max(x1 - x0, y1 - y0) + 2 * around) / cells
        self._corner = (x0 - around, y0 - around)
        shape = tuple(math.ceil((span + 2 * around) / self._cell) for span in (y1 - y0, x1 - x0))
        heights = self._spread(courses, shape)
        down, across = (slope / self._cell for slope in np.gradient(heights))
        # Lit from the left, and only just: the lines carry the shape.
        light = 1 - 0.045 * np.tanh(8 * across)
        self._relief = np.dstack([heights, np.hypot(down, across), light]).astype(np.float32)
        self._to_cells = np.array(
            [
                [1 / self._cell, 0, -self._corner[0] / self._cell - 0.5],
                [0, 1 / self._cell, -self._corner[1] / self._cell - 0.5],
                [0, 0, 1.0],
            ]
        )
        ups = float(np.ptp(heights))
        self._interval = next((step for step in (5, 10, 20, 25, 50, 100) if ups / step <= 26), 200)

    def _spread(self, courses: Sequence[Course], shape: tuple[int, ...]) -> NDArray[np.float32]:
        total, count = np.zeros(shape, np.float32), np.zeros(shape, np.float32)
        for course in courses:
            if course.altitudes is None:
                continue
            column = ((course.x - self._corner[0]) / self._cell).astype(int)
            row = ((course.y - self._corner[1]) / self._cell).astype(int)
            np.add.at(total, (row, column), course.altitudes)
            np.add.at(count, (row, column), 1)
        on_track = (count > 0).astype(np.float32)
        height = np.where(count > 0, total / np.maximum(count, 1), 0).astype(np.float32)
        spread = np.full(shape, float(height[count > 0].mean()) if on_track.any() else 0.0)
        for reach in (45, 20, 9, 4):
            near = cv2.GaussianBlur(on_track, (0, 0), reach)
            local = cv2.GaussianBlur(height * on_track, (0, 0), reach) / np.maximum(near, 1e-9)
            sure = np.clip(near * reach * 1.2, 0, 1)
            spread = spread * (1 - sure) + local * sure
        return cv2.GaussianBlur(spread.astype(np.float32), (0, 0), 1.5)  # type: ignore[return-value]

    def seen(self, camera: Camera, width: int) -> Pixels:
        height = len(camera.scales)
        # Heights are smooth: a third of the pixels carries them, the lines are cut at full size.
        small = (math.ceil(width / 3), math.ceil(height / 3))
        from_small = np.array([[3, 0, 1.5], [0, 3, 1.5], [0, 0, 1.0]])
        view = cv2.warpPerspective(
            self._relief,
            self._to_cells @ np.linalg.inv(camera.matrix) @ from_small,
            small,
            flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
            borderMode=cv2.BORDER_REPLICATE,
        )
        light = np.clip(_PAPER * view[..., 2:], 0, 255).astype(np.uint8)
        paper = np.asarray(cv2.resize(light, (width, height)), np.uint8)
        cubic = cv2.INTER_CUBIC
        heights = np.asarray(
            cv2.resize(view[..., 0], (width, height), interpolation=cubic), np.float32
        )
        steep = np.asarray(cv2.resize(view[..., 1], (width, height)), np.float32)
        steep *= np.float32(camera.scales[0])
        np.maximum(steep, np.float32(1e-4), out=steep)
        unit = min(width, height) / 1080
        fine = self._lines(heights, steep, self._interval, 1.5 * unit, 0.55)
        bold = self._lines(heights, steep, 5 * self._interval, 2.4 * unit, 0.9)
        lay(paper, np.maximum(fine, bold), _CONTOUR)
        return paper

    @staticmethod
    def _lines(
        heights: NDArray[np.float32],
        steep: NDArray[np.float32],
        step: int,
        thick: float,
        share: float,
    ) -> Mask:
        """Contours every `step` metres, `thick` pixels wide, and none where it is flat.

        `steep` is how many metres the ground rises over a pixel.
        """
        # In place throughout: this runs over every pixel of every frame that moves.
        away = heights * np.float32(1 / step)
        away += np.float32(0.5)
        away -= np.floor(away)
        away -= np.float32(0.5)
        np.abs(away, out=away)
        away *= np.float32(-step)
        away /= steep
        away += np.float32(thick / 2 + 0.5)
        np.clip(away, 0, 1, out=away)
        away *= np.minimum(steep * np.float32(150 / step), np.float32(1))
        away *= np.float32(255 * share)
        return away.astype(np.uint8)
