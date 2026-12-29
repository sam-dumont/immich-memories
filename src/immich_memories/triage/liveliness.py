"""How lively the moment in a picture is, from 0 (still) to 1 (in full swing).

Three answers read off a frame's scene print, calm, middle and lively, trained on public
photographs alone (`bundled_heads/public-liveliness-v1.md`). A reading is where they balance.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np

BUNDLE = Path(__file__).with_name("bundled_heads") / "public-liveliness-v1.npz"
PICTURE_HEAD = "picture-liveliness"
# Change it with the bundle: the shots of a film are then read again.
PICTURE_VERSION = "liveliness-v1"
# What only calm and only lively photographs read as on average, by photographers the head never
# saw. It is careful, so whole sets of either read nearer the middle than they are.
_ALL_CALM, _ALL_LIVELY = 0.253, 0.787


@dataclass(frozen=True)
class LivelinessHead:
    encoder_key: str
    coef: np.ndarray
    intercept: np.ndarray

    @classmethod
    @cache
    def load(cls) -> LivelinessHead:
        with np.load(BUNDLE, allow_pickle=False) as saved:
            meta = json.loads(str(saved["meta"]))
            return cls(str(meta["encoder_key"]), saved["coef"], saved["intercept"])

    def read(self, scene_print: np.ndarray) -> float:
        """One picture's reading, 0 to 1."""
        answers = self.coef @ scene_print + self.intercept
        _calm, middle, lively = np.exp(answers - np.logaddexp.reduce(answers))
        return float(middle / 2 + lively)


def straightened(reading: float) -> float:
    """A reading without the head's pull to the middle; a sure one lies past 0 or 1.

    Meant for the average of many pictures, which it puts where their true answers average.
    """
    return (reading - _ALL_CALM) / (_ALL_LIVELY - _ALL_CALM)
