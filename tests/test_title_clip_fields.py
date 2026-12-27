"""Trimming a clip for a title must not quietly discard the rest of it.

AssemblyClip carries sixteen fields. Both title paths rebuilt it by hand with
eight, so turning on content-backed titles dropped a user-set rotation, the
music-ducking flag, and the place caption on the closing clip.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from unittest.mock import MagicMock

from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.title_inserter import TitleInserter


def _rich_clip() -> AssemblyClip:
    return AssemblyClip(
        path=Path("/tmp/clip.mp4"),
        duration=10.0,
        date="2024-02-07",
        asset_id="a1",
        rotation_override=90,
        llm_emotion="excited",
        latitude=50.8,
        longitude=4.3,
        location_name="Jette",
        outgoing_transition="fade",
        is_photo=True,
        has_music=True,
    )


def test_trimming_the_first_clip_keeps_everything_it_did_not_change() -> None:
    clips = [_rich_clip()]

    settings = AssemblySettings(encoding_plan=standalone_assembly_encoding_plan())
    # WHY: the prober is never reached by a trim; it stands in for FFmpeg probing.
    TitleInserter(settings, MagicMock())._trim_first_clip(clips, 2.0, shown=True)

    trimmed = clips[0]
    assert trimmed.duration == 8.0, "the trim itself still applies"
    assert trimmed.input_seek == 2.0
    assert trimmed.head_reach == 2.0, "what the title took still shows under the join out of it"
    changed = {"duration", "input_seek", "head_reach"}
    untouched = {f.name for f in dataclasses.fields(AssemblyClip)} - changed
    original = _rich_clip()
    for name in untouched:
        assert getattr(trimmed, name) == getattr(original, name), name
