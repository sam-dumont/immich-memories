"""How a film's own values relate to light, for everything that makes a picture darker or lighter.

In ordinary video and in HLG a share of a value is about the same share of what a screen shows. PQ
counts light in steps of the eye, so the same share of its value is far darker. What darkens or
lifts a picture asks here, and looks the same in every film.

Values are shares of the film's full range, 0 for black and 1 for its brightest.
"""

from __future__ import annotations

from functools import lru_cache

import cv2
import numpy as np

__all__ = ["as_film", "as_video", "darker", "dimmed", "share_kept"]

_M1, _M2 = 2610 / 16384, 2523 / 32
_C1, _C2, _C3 = 3424 / 4096, 2413 / 128, 2392 / 128
_A, _B, _C = 0.17883277, 0.28466892, 0.55991073
# How an ordinary screen turns values into light (BT.1886), and what its white is in an HDR film
# (BT.2408). It is how the film's ordinary pictures get into it too.
_SCREEN = 2.4
_WHITE_NITS = 203.0
_PQ_NITS, _HLG_NITS, _HLG_GAMMA = 10_000.0, 1000.0, 1.2
# The light a share of a value leaves, as the month cards always had it.
_SHARE = 2.2
_CODES, _SHARES = 1024, 256


def darker(code: np.ndarray, kept: float | np.ndarray, transfer: str | None) -> np.ndarray:
    """Values with this share left of what a screen shows."""
    if transfer != "pq":
        return code * kept
    return _pq(_pq_light(code) * kept**_SHARE)


def dimmed(picture: np.ndarray, kept: float, transfer: str | None) -> np.ndarray:
    """A whole picture with this share left of what a screen shows, in whole numbers."""
    if transfer != "pq":
        return cv2.multiply(picture, (kept,) * 4)
    top = np.iinfo(picture.dtype).max
    values = np.arange(top + 1, dtype=np.float32) / top
    return np.rint(darker(values, kept, transfer) * top).astype(picture.dtype)[picture]


def share_kept(
    code: np.ndarray, kept: np.ndarray, transfer: str | None, *, colour: bool = False
) -> np.ndarray:
    """What to multiply each value with to leave this share of what a screen shows.

    `colour` is for a plane of colour differences, which follow the light far less in PQ.
    """
    if transfer != "pq":
        return kept
    level = np.rint(np.clip(kept, 0, 1) * (_SHARES - 1)).astype(np.intp)
    if colour:
        return _colour_shares()[level]
    row = np.rint(np.clip(code, 0, 1) * (_CODES - 1)).astype(np.intp)
    return _light_shares()[row, level]


def as_video(code: np.ndarray, transfer: str | None) -> np.ndarray:
    """An HDR film's colours as ordinary video has them, 1 being white.

    A colour lighter than that gets as light as ordinary video can show it, and stays itself: cut
    off channel by channel, sand in the sun turns green.
    """
    if transfer == "pq":
        nits = _pq_light(code) * _PQ_NITS
    elif transfer == "hlg":
        code = np.clip(code, 0, 1)
        scene = np.where(code <= 0.5, code**2 / 3, (np.exp((code - _C) / _A) + _B) / 12)
        nits = scene**_HLG_GAMMA * _HLG_NITS
    else:
        return code
    video = (nits / _WHITE_NITS) ** (1 / _SCREEN)
    return video / np.maximum(1, video.max(axis=-1, keepdims=True))


def as_film(video: np.ndarray, transfer: str | None) -> np.ndarray:
    """Ordinary video's values as this film has them."""
    nits = np.maximum(video, 0) ** _SCREEN * _WHITE_NITS
    if transfer == "pq":
        return _pq(nits / _PQ_NITS)
    if transfer == "hlg":
        scene = np.minimum(nits / _HLG_NITS, 1) ** (1 / _HLG_GAMMA)
        above = _A * np.log(np.maximum(12 * scene - _B, 1e-6)) + _C
        return np.where(scene <= 1 / 12, np.sqrt(3 * scene), above)
    return video


def _pq_light(code: np.ndarray) -> np.ndarray:
    """The light of PQ values, 1 for 10,000 nits."""
    power = np.clip(code, 0, 1) ** (1 / _M2)
    return (np.maximum(power - _C1, 0) / (_C2 - _C3 * power)) ** (1 / _M1)


def _pq(light: np.ndarray) -> np.ndarray:
    power = light**_M1
    return ((_C1 + _C2 * power) / (1 + _C3 * power)) ** _M2


@lru_cache(maxsize=1)
def _light_shares() -> np.ndarray:
    code = np.arange(_CODES, dtype=np.float64)[:, None] / (_CODES - 1)
    kept = np.arange(_SHARES, dtype=np.float64)[None] / (_SHARES - 1)
    shares = darker(code, kept, "pq") / np.maximum(code, 1e-9)
    # WHY: at no light the curve is not quite zero, and nothing may get lighter.
    return np.clip(shares, 0, 1).astype(np.float32)


@lru_cache(maxsize=1)
def _colour_shares() -> np.ndarray:
    # A tenth less at most, where a quarter of the light goes.
    return (np.arange(_SHARES, dtype=np.float32) / (_SHARES - 1)) ** np.float32(0.33)
