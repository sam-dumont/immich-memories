"""A shared slot waits for the joins the film will really play on either side (#2468)."""

from __future__ import annotations

from pathlib import Path

import pytest

from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.join_policy import LONG_FADE
from immich_memories.processing.shared_slot_renderer import _join_overlaps


def _clip(asset_id: str, seconds: float, outgoing: str | None = None) -> AssemblyClip:
    return AssemblyClip(
        Path(f"{asset_id}.mp4"), seconds, asset_id=asset_id, outgoing_transition=outgoing
    )


def test_a_long_fade_beside_a_short_shot_is_waited_for_as_the_fade_it_plays_as():
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(),
        transition="crossfade",
        transition_duration=0.5,
    )
    short = _clip("short", 1.6, outgoing=LONG_FADE)
    cells = [_clip("a", 4.0, outgoing=LONG_FADE), _clip("b", 4.0, outgoing=LONG_FADE)]
    long_after = _clip("next", 6.0)

    opening, closing = _join_overlaps(cells, short, long_after, settings)

    # The shot before is too short for a long fade, so the assembler plays a fade; the
    # one after has room, so the slot's own long fade stays.
    assert opening == pytest.approx(0.5)
    assert closing == pytest.approx(1.0)
