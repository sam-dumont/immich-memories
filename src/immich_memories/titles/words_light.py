"""How light white letters are over an HDR film's own picture, in PQ and in HLG alike.

75 % of the scale is an HLG film's own white, 203 nits, but about 1,000 nits in PQ: the same
title glowed in one film and not in the other.
"""

from __future__ import annotations

import math

import numpy as np

from immich_memories.processing.encoding_plan import HdrTransfer

from .behind_text import TEXT_DARKENING
from .colors import HDR_GRAPHICS_WHITE

# A touch lighter than the film's own white. Over a picture so light that they would drown in it,
# the letters stay this many times as light as it, up to the most HLG can show.
_WORDS_NITS, _STEP, _MOST_NITS = 300.0, 2.5, 1000.0
_LUMA = np.array([0.2627, 0.6780, 0.0593])

_PQ_NITS, _HLG_NITS, _HLG_GAMMA = 10_000.0, 1000.0, 1.2
_M1, _M2 = 2610 / 16384, 2523 / 32
_C1, _C2, _C3 = 3424 / 4096, 2413 / 128, 2392 / 128
_A, _B, _C = 0.17883277, 0.28466892, 0.55991073


def share_of(nits: float, transfer: HdrTransfer) -> float:
    """Where a grey this light sits on the film's scale, from 0 to 1."""
    if transfer is HdrTransfer.PQ:
        light = (nits / _PQ_NITS) ** _M1
        return ((_C1 + _C2 * light) / (1 + _C3 * light)) ** _M2
    scene = (nits / _HLG_NITS) ** (1 / _HLG_GAMMA)
    return math.sqrt(3 * scene) if scene <= 1 / 12 else _A * math.log(12 * scene - _B) + _C


def nits_of(share: float, transfer: HdrTransfer) -> float:
    """How light a grey at this place on the film's scale is."""
    if transfer is HdrTransfer.PQ:
        code = share ** (1 / _M2)
        return _PQ_NITS * (max(0.0, code - _C1) / (_C2 - _C3 * code)) ** (1 / _M1)
    scene = share**2 / 3 if share <= 0.5 else (math.exp((share - _C) / _A) + _B) / 12
    return _HLG_NITS * scene**_HLG_GAMMA


def behind_words(picture: np.ndarray) -> np.ndarray:
    """A small copy of a clip's frame, as dark as the GPU renderer makes it behind the words."""
    import cv2

    scale = 65535.0 if picture.dtype == np.uint16 else 1.0
    small = cv2.resize(picture, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32) / scale
    return np.clip(small - TEXT_DARKENING, 0, 1)


def words_white(transfer: HdrTransfer, behind: np.ndarray | None) -> int:
    """The brightest a white letter is drawn, of 255, over a picture in the film's transfer.

    `behind` is that picture, RGB from 0 to 1; its lightest tenth where the words stand counts.
    Without one the frames are drawn in SDR and converted later, and keep the ceiling they have.
    """
    if behind is None or transfer is HdrTransfer.NONE:
        return HDR_GRAPHICS_WHITE
    rows, columns = behind.shape[:2]
    middle = behind[rows // 4 : rows - rows // 4, columns // 10 : columns - columns // 10]
    lightest = float(np.percentile(middle @ _LUMA, 90))
    nits = min(max(_WORDS_NITS, _STEP * nits_of(lightest, transfer)), _MOST_NITS)
    return round(255 * share_of(nits, transfer))
