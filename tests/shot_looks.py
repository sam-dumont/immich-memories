"""Shots that look as lively as a test says, read the way the picture head reads them."""

from __future__ import annotations

from immich_memories.triage.heads import HeadFact
from immich_memories.triage.liveliness import PICTURE_HEAD, PICTURE_VERSION, straightened

# Somebody posing, a walk through a town, children at play, a match.
POSED, STROLL, PLAY, SPORT = 0.05, 0.4, 0.65, 0.95


def looks(energy: float) -> HeadFact:
    """The reading of a shot whose true liveliness is this, from 0 to 1."""
    calm, lively = straightened(0.0), straightened(1.0)
    return HeadFact(PICTURE_HEAD, "lively", (energy - calm) / (lively - calm), PICTURE_VERSION)
