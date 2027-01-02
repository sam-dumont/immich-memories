"""Play a single video at its own length, or a chain of sounds every two beats."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.analysis.dynamic.cost import CHAIN, CHAIN_BEATS
from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS
from immich_memories.analysis.dynamic.units import Need, Unit
from immich_memories.generate_beat_redraws import slot_canvas
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TransitionType,
)
from immich_memories.processing.drawn_file import CannotDraw
from immich_memories.processing.encoding_plan import intermediate_encoding_plan
from immich_memories.processing.ffmpeg_prober import FILM_WITHOUT_VIDEO_FPS
from immich_memories.processing.video_assembler import VideoAssembler

if TYPE_CHECKING:
    from immich_memories.generate_dynamic import Studio, UnitToDraw


def at_tempo(unit: Unit, period: float, planned: float) -> Unit:
    """Charge the chain's actual time to the same photos as any other passage."""
    if unit.effect != CHAIN or len(unit.pictures) == 1 or not period:
        return unit
    per_piece = CHAIN_BEATS * period / planned
    counts = [need.pictures for need in unit.needs]
    return replace(
        unit,
        needs=tuple(Need(n, n * per_piece, n * per_piece) for n in counts),
        beats=len(unit.pictures) * per_piece,
    )


def draw_chain(asked: UnitToDraw, _clips: Sequence[AssemblyClip], studio: Studio) -> AssemblyClip:
    """Draw the extra videos as a single moving clip with its original sound."""
    settings = studio.settings
    start = "begins" if len(asked.unit.pictures) == 1 else "peak"
    windows = [
        (studio.pictures[row.asset_id].path, row.options[start], row.options["ends"])
        for row in asked.unit.pictures
    ]
    output = studio.directory / f"{asked.unit.key}.mp4"
    play_chain(windows, output, settings, slot_canvas(studio.params, settings))
    return AssemblyClip(output, asked.seconds)


def play_chain(
    windows: Sequence[tuple[Path, float, float]],
    output: Path,
    settings: AssemblySettings,
    canvas: tuple[int, int],
) -> None:
    """Use the film's video crop, colour and clock. Round the cuts, so errors don't add up."""
    fps = settings.frame_rate or FILM_WITHOUT_VIDEO_FPS
    seconds = CHAIN_BEATS * (settings.beat_period or PLANNED_BEAT_SECONDS)
    if len(windows) == 1:
        seconds = windows[0][2] - windows[0][1]
    clips = []
    start = 0
    for n, (path, peak, end) in enumerate(windows, 1):
        stop = int(n * seconds * fps)
        frames = stop - start
        if peak + frames / fps > end:
            raise CannotDraw("Two beats would play past a checked sound")
        # Assembly takes int(duration * fps) frames, including the sound up to that cut.
        duration = min((frames + 0.5) / fps, end - peak)
        clips.append(AssemblyClip(path, duration, input_seek=peak, asset_id=str(n)))
        start = stop
    inside = AssemblySettings(
        intermediate_encoding_plan(settings.encoding_plan),
        frame_rate=fps,
        auto_resolution=False,
        target_resolution=canvas,
        scale_mode=settings.scale_mode,
        transition=TransitionType.CUT,
        normalize_clip_audio=False,
    )
    VideoAssembler(inside).assemble(clips, output)
