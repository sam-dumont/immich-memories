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


def test_a_slot_after_a_chapter_card_waits_for_the_fade_it_now_gets():
    """A card fades into a slot instead of dipping (no overlap), so the slot's cells come
    in slowly under that fade, as after any other fade."""
    from immich_memories.processing.slot_timing import SlotTiming

    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(),
        transition="smart",
        transition_duration=0.5,
    )
    chapter = AssemblyClip(Path("map.mp4"), 3.0, asset_id="location_town", is_title_screen=True)
    cells = [_clip("a", 4.0), _clip("b", 4.0)]

    opening, _ = _join_overlaps(cells, chapter, None, settings)

    assert opening == pytest.approx(0.5)
    timing = SlotTiming.around(4.0, opening, 0.5, "slide")
    # Slow under the fade, then fast past it, landing eased.
    assert 0 < timing.progress(0.5) < 0.3 and timing.progress(timing.landed[0]) == 1.0
