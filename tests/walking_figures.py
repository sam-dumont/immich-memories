"""Videos of a drawn figure who walks, and what finds it by its colour in place of the real models."""

from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np

from immich_memories.analysis.clips.walk_readings import People

RATE = 30
# Seconds the figure takes for a step with both legs.
STRIDE = 1.0
FIGURE = (230, 30, 230)
# Another coat, which `FindsTheFigure` knows for the same body.
OTHER_COAT = (160, 85, 250)

_STANDARD = ("-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p")
_AS_BT2020 = ":out_color_matrix=bt2020:out_range=tv,format=yuv420p10le"
_IN_HLG = (
    *("-c:v", "libx265", "-preset", "ultrafast", "-crf", "14", "-tag:v", "hvc1"),
    *("-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc"),
    "-x265-params",
    f"colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc:keyint={RATE}:log-level=error",
)


def figure_on(
    frame: np.ndarray,
    middle: float,
    top: float,
    high: float,
    second: float,
    stride: float = 1.0,
    coat: tuple[int, int, int] = FIGURE,
) -> None:
    """Draws the figure at this moment of its walk; the places are shares of the frame."""
    rows, columns = frame.shape[:2]
    tall, x, y = high * rows, middle * columns, top * rows
    swing = stride * np.sin(2 * np.pi * second / STRIDE)
    hip, neck = y + 0.55 * tall, y + 0.17 * tall
    cv2.circle(frame, (round(x), round(y + 0.085 * tall)), round(0.085 * tall), FIGURE, -1)
    thick = max(2, round(0.09 * tall))
    cv2.line(frame, (round(x), round(neck)), (round(x), round(hip)), coat, round(thick * 1.8))
    for way in (1, -1):
        foot = x + way * swing * 0.2 * tall
        cv2.line(
            frame, (round(x), round(hip)), (round(foot), round(y + 0.96 * tall)), FIGURE, thick
        )


def _wall(seed: int, colour: tuple[int, int, int], size: tuple[int, int]) -> np.ndarray:
    random = np.random.default_rng(seed)
    wall = np.full((size[1], size[0], 3), colour, np.uint8)
    for _ in range(size[0] // 5):
        spot = int(random.integers(0, size[0])), int(random.integers(0, size[1]))
        shade = np.clip(np.array(colour) + random.integers(-35, 35, 3), 0, 255).tolist()
        cv2.circle(wall, spot, int(random.integers(3, 9)), shade, -1)
    return wall


def walk_past(
    seconds: float,
    colour: tuple[int, int, int],
    *,
    phase: float = 0.0,
    place: tuple[float, float, float] = (0.5, 0.35, 0.45),
    size: tuple[int, int] = (270, 480),
    speed: float = 0.022,
    swing: float = 1.0,
    coat: tuple[int, int, int] = FIGURE,
) -> np.ndarray:
    """The camera goes along with the figure past a wall. `phase` is where in its step it starts,
    `speed` how many widths of the picture the wall goes by a frame, `swing` how far its legs go."""
    wide, high = size
    count = round(seconds * RATE)
    step = speed * wide
    wall = _wall(sum(colour), colour, (round(step * count) + 2 * wide, high))
    frames = []
    for n in range(count):
        left = round(step * n)
        frame = wall[:, left : left + wide].copy()
        figure_on(frame, *place, n / RATE + phase, swing, coat)
        frames.append(frame)
    return np.stack(frames)


def walk_away(seconds: float, colour: tuple[int, int, int], **figure: float) -> np.ndarray:
    """Seen from behind and above: the ground goes by from the top of the picture to its bottom."""
    wide, high = 270, 480
    count = round(seconds * RATE)
    ground = _wall(5, colour, (6 * count + high, wide)).transpose(1, 0, 2)
    frames = []
    for n in range(count):
        top = 6 * (count - n)
        frame = ground[top : top + high].copy()
        figure_on(frame, 0.5, 0.35, 0.45, n / RATE, **figure)
        frames.append(frame)
    return np.stack(frames)


def save_video(
    path: Path, frames: np.ndarray, size: tuple[int, int] | None = None, *, hlg: bool = False
) -> Path:
    """A file as Immich serves one: its index in front, a keyframe every second. H.264, or H.265 in
    10 bits whose values are HLG ones, as phones record."""
    high, wide = frames.shape[1:3]
    scaled = (
        []
        if size is None
        else ["-vf", f"scale={size[0]}:{size[1]}:flags=neighbor" + (_AS_BT2020 if hlg else "")]
    )
    command = [
        *("ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24"),
        *("-s", f"{wide}x{high}", "-r", str(RATE), "-i", "-", *scaled),
        *(_IN_HLG if hlg else _STANDARD),
        *("-g", str(RATE), "-movflags", "+faststart", str(path)),
    ]
    subprocess.run(command, input=frames.tobytes(), check=True, capture_output=True)
    return path


class FindsTheFigure:
    """Looks at the picture it is given, as the real models do."""

    key = "finds-the-figure"

    def __init__(self) -> None:
        self.looked = 0

    def people(self, picture: np.ndarray) -> People:
        self.looked += 1
        red, green, blue = picture.astype(int).transpose(2, 0, 1)
        figure = (red > 150) & (blue > 150) & (green < 100)
        scores = np.zeros(1, np.float32)
        boxes = np.zeros((1, 4), np.float32)
        masks = np.full((1, 78, 78), -5, np.float32)
        if figure.sum() > 100:
            rows, columns = np.nonzero(figure)
            top, bottom = rows.min(), rows.max() + 1
            left, right = columns.min(), columns.max() + 1
            size = np.array([picture.shape[1], picture.shape[0]] * 2)
            box = ((left + right) / 2, (top + bottom) / 2, right - left, bottom - top)
            scores[0], boxes[0] = 0.95, np.array(box) / size
            small = cv2.resize(figure.astype(np.float32), (78, 78), interpolation=cv2.INTER_AREA)
            masks[0] = small * 10 - 5
        return scores, boxes, masks

    def faces(self, _picture: np.ndarray) -> list:
        return []
