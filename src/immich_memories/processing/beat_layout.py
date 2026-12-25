"""Content lengths that put the film's joins on the music's beat, set before titles (#2473).

The lengths are chosen before the title borrows the first clip's opening and the
ending its close. A still, or a shared slot, the beat redraws is then drawn once, and the title's deblur
and the ending play from that drawing. Choosing them after the borrow redrew the first
still from its start, so its move jumped back at the title's cut.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from immich_memories.processing.assembly_config import AssemblyClip, AssemblySettings

if TYPE_CHECKING:
    from immich_memories.processing.beat_cuts import StillLengths

logger = logging.getLogger(__name__)


def lengths_on_the_beat(
    clips: list[AssemblyClip], settings: AssemblySettings, fps: int
) -> list[AssemblyClip]:
    """The content clips at the lengths that land the film's joins on its beat."""
    if not settings.beat_times or not clips:
        return clips
    from immich_memories.processing.assembly_engine import decide_transitions
    from immich_memories.processing.beat_cuts import on_the_beat
    from immich_memories.processing.join_policy import fit_joins
    from immich_memories.processing.timeline_preview import film_sequence

    sequence = film_sequence(clips, settings.title_screens)
    slots = [index for index, clip in enumerate(sequence) if not clip.is_title_screen]
    if len(slots) != len(clips):
        logger.warning("The film could not be laid out for its beat; its cuts stay where they are")
        return clips
    fade = settings.effective_transition_duration
    transitions = fit_joins(
        decide_transitions(sequence, settings.transition, fade),
        [clip.duration for clip in sequence],
        fade,
    )

    def drawer(clip: AssemblyClip) -> StillLengths | None:
        return settings.slot_lengths if clip.cells else settings.still_lengths

    def can(clip: AssemblyClip) -> bool:
        draws = drawer(clip)
        return draws is not None and draws.can(clip)

    moved = on_the_beat(
        sequence,
        transitions,
        fps,
        int(fade * fps),
        settings.beat_times,
        settings.beat_period,
        redrawn=can,
        cues=settings.song_cues,
    )
    timed = []
    for clip, slot in zip(clips, slots, strict=True):
        grown = moved[slot].duration - sequence[slot].duration
        new = clip if grown == 0 else replace(clip, duration=clip.duration + grown)
        draws = drawer(clip)
        timed.append(new if draws is None else _redrawn(draws, clip, new))
    return timed


def _redrawn(stills: StillLengths, old: AssemblyClip, new: AssemblyClip) -> AssemblyClip:
    """A still or a shared slot whose length the beat changed, drawn again at it; the old one
    if it can't be."""
    if new is old or not (new.is_photo or new.cells):
        return new
    drawn = stills(new)
    if drawn is None:
        logger.warning("%s could not be drawn at its beat length; it keeps its own", old.path.name)
        return old
    return replace(
        new,
        path=drawn.path,
        gain_map_hdr=drawn.gain_map_hdr,
        rotation_override=drawn.rotation_override,
        input_seek=0.0,
        cells=drawn.cells,
        slot_timing=drawn.slot_timing,
    )
