"""A film's music brief as Flash reads it: one description of the whole song."""

from __future__ import annotations

from immich_memories.audio.generators.ace_step_captions import MOOD_PROFILES, ACECaptionResult
from immich_memories.audio.music_brief import MusicBrief

# The longest description a Flash service accepts (`flash_service.parse_take`).
_MAX_CAPTION = 4000


def brief_caption(brief: MusicBrief) -> ACECaptionResult:
    """The caption, key and meter the brief asks for."""
    parts = [f"{brief.style} instrumental", MOOD_PROFILES[brief.mood].word, brief.instruments]
    return ACECaptionResult(
        caption=f"{', '.join(filter(None, parts))}. Music for {brief.theme}."[:_MAX_CAPTION],
        lyrics="",
        bpm=brief.bpm,
        key_scale=brief.key_scale,
        time_signature="4",
        mood_key=brief.mood,
        style_key=brief.genre,
    )
