"""How the run of faces brings a photo nearer to the light and tint of the others, written out as it
was when the look was approved: in ordinary video's values, 1 being white.

The numbers are written out here and not taken from the app, so that a fault there shows."""

from __future__ import annotations

import cv2
import numpy as np

from immich_memories.processing.face_run import Face

_LIGHT, _TOWARDS_IT, _DARKER, _LIGHTER, _TOWARDS_THE_TINT = 158 / 255, 0.55, 0.82, 1.28, 0.4
# BT.2087: the light of BT.709 colours as BT.2020 has it.
_WIDE = np.array([[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.088, 0.8956]])
_LUMA = np.array([0.2627, 0.678, 0.0593])
_WHITE = 203.0


def approved(video: np.ndarray, face: Face, tint: np.ndarray) -> np.ndarray:
    lab = cv2.cvtColor(video.astype(np.float32), cv2.COLOR_RGB2LAB)
    level = np.clip(lab[..., 0] / 100, 0, 1)
    power = float(np.clip((_LIGHT / face.light) ** _TOWARDS_IT, _DARKER, _LIGHTER))
    lab[..., 0] = 100 * (1 - (1 - level) ** power if power > 1 else level ** (1 / power))
    share = np.minimum(1, np.minimum(level * 3, (1 - level) * 4 + 0.25))
    for n in (0, 1):
        lab[..., n + 1] += _TOWARDS_THE_TINT * (tint[n] - face.tint[n]) * share
    return cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)


def in_the_film(video: np.ndarray, transfer: str) -> np.ndarray:
    """An ordinary picture's values as an HDR film of this kind has them (BT.2408, BT.2100)."""
    nits = _WHITE * np.clip(video, 0, None) ** 2.4 @ _WIDE.T
    if transfer == "pq":
        power = (nits / 10_000) ** (2610 / 16384)
        return ((3424 / 4096 + 2413 / 128 * power) / (1 + 2392 / 128 * power)) ** (2523 / 32)
    luminance = np.maximum(nits @ _LUMA, 1e-9)[..., None] / 1000
    scene = nits / 1000 * luminance ** (1 / 1.2 - 1)
    above = 0.17883277 * np.log(np.maximum(12 * scene - 0.28466892, 1e-9)) + 0.55991073
    return np.where(scene <= 1 / 12, np.sqrt(3 * scene), above)


def as_ordinary(film: np.ndarray, transfer: str) -> np.ndarray:
    """The way back, for what is no lighter than white."""
    if transfer == "pq":
        power = np.clip(film, 0, 1) ** (32 / 2523)
        lifted = np.maximum(power - 3424 / 4096, 0) / (2413 / 128 - 2392 / 128 * power)
        nits = 10_000 * lifted ** (16384 / 2610)
    else:
        above = (np.exp((film - 0.55991073) / 0.17883277) + 0.28466892) / 12
        scene = np.where(film <= 0.5, film**2 / 3, above)
        nits = 1000 * scene * np.maximum(scene @ _LUMA, 1e-9)[..., None] ** 0.2
    return np.clip(nits @ np.linalg.inv(_WIDE).T / _WHITE, 0, 1) ** (1 / 2.4)
