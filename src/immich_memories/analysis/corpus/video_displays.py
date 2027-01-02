"""Recognise gauges that stay put over different scenes in a set of videos."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations

import cv2
import numpy as np


@dataclass(frozen=True)
class _Preview:
    key: str
    light: np.ndarray
    ink: int


def _read(key: str, gray: np.ndarray | None) -> _Preview | None:
    if gray is None or min(gray.shape) < 32 or max(gray.shape) > 4 * min(gray.shape):
        return None
    h, w = gray.shape
    scale = 576 / max(h, w)
    light = cv2.resize(gray, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    # Thin, bright strokes can belong to a readout. Ignore broad areas like sky.
    thin = cv2.morphologyEx(light, cv2.MORPH_TOPHAT, np.ones((11, 11), np.uint8))
    ink = (light > 175) & (thin > 35)
    # A bit per stroke pixel lets a whole frame comparison be an integer intersection.
    return _Preview(key, light, int.from_bytes(np.packbits(ink).tobytes(), "big"))


def _pixels(bits: int, frame: np.ndarray) -> np.ndarray:
    packed = np.frombuffer(bits.to_bytes((frame.size + 7) // 8, "big"), np.uint8)
    return np.unpackbits(packed, count=frame.size).reshape(frame.shape)


def _moves(first: _Preview, second: _Preview, third: _Preview, overlap: int) -> bool:
    """Bright texture can overlap in a slow pan. A fixed readout aligns best without a shift."""
    for one, a, b in ((first, second, third), (second, first, third), (third, first, second)):
        ink = _pixels(one.ink, one.light)
        pair = _pixels(a.ink & b.ink, one.light)
        for moving, fixed in ((ink, pair), (ink.T, pair.T)):
            if np.count_nonzero(moving[1:] & fixed[:-1]) > overlap:
                return True
            if np.count_nonzero(moving[:-1] & fixed[1:]) > overlap:
                return True
    return False


def _instruments(shared: int, changing: np.ndarray) -> bool:
    ink = _pixels(shared, changing)
    # A moving subject in front of a static wall does not put gauges on it. The
    # scenery has to change next to the strokes that appear to stay in place.
    nearby = cv2.dilate(changing, np.ones((15, 15), np.uint8))
    if np.count_nonzero(ink & (nearby > 50)) < shared.bit_count() / 2:
        return False
    groups = cv2.dilate(ink, np.ones((9, 9), np.uint8))
    boxes = cv2.connectedComponentsWithStats(groups)[2][1:]
    return sum(min(w, h) >= min(changing.shape) / 10 for _, _, w, h, _ in boxes) >= 2


def _same_display(first: _Preview, second: _Preview, third: _Preview) -> bool:
    shared = first.ink & second.ink & third.ink
    if shared.bit_count() < first.light.size / 300:
        return False
    # A clock on the wall across three takes of the same room is part of the room.
    for a, b in combinations((first, second, third), 2):
        changed = cv2.absdiff(a.light[::4, ::4], b.light[::4, ::4]) > 30
        if changed.mean() < 0.1:
            return False
    changing = np.ptp([first.light, second.light, third.light], axis=0)
    return _instruments(shared, changing) and not _moves(first, second, third, shared.bit_count())


def _matching(pictures: Iterable[tuple[str, np.ndarray | None]]) -> set[str]:
    found: set[str] = set()
    # Keep memory and work bounded even for a whole year of video. Three
    # independent views prevent one matching pair of near copies from deciding it.
    recent: deque[_Preview] = deque(maxlen=16)
    for key, gray in pictures:
        if (frame := _read(key, gray)) is None:
            continue
        peers = [p for p in recent if frame.light.shape == p.light.shape]
        for first, second in combinations(peers, 2):
            if _same_display(first, second, frame):
                found.update((first.key, second.key, frame.key))
        recent.append(frame)
    return found


def fixed_display(frames: Sequence[np.ndarray]) -> bool:
    """Whether a clip's own sampled greyscale frames show the same gauges."""
    return len(frames) >= 3 and bool(_matching((str(i), frame) for i, frame in enumerate(frames)))


def _decode(key: str, read_preview: Callable[[str], bytes | None]) -> np.ndarray | None:
    try:
        if not (data := read_preview(key)):
            return None
        return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_REDUCED_GRAYSCALE_2)
    except (OSError, cv2.error):
        return None


def videos_with_displays(
    videos: Sequence[str],
    read_preview: Callable[[str], bytes | None] | None,
    measured: Mapping[str, Mapping[str, object]] | None = None,
) -> set[str]:
    """Prefer a clip's own samples. Cached previews can establish a repeated display too."""
    facts = measured or {}
    found = {key for key in videos if facts.get(key, {}).get("fixed_display")}
    if read_preview and len(videos) >= 3:
        found.update(_matching((key, _decode(key, read_preview)) for key in dict.fromkeys(videos)))
    return found
