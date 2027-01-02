"""Hold the first frame of the chosen interval of a Live Photo, then play it whole."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.processing.burst_encoding import append_encoding_args, burst_encoding_plan
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import apply_hardware_encode
from immich_memories.processing.hdr_utilities import get_colorspace_filter
from immich_memories.processing.probe_cache import ProbeCache

if TYPE_CHECKING:
    from immich_memories.generate_dynamic import Studio, UnitToDraw
    from immich_memories.processing.assembly_config import AssemblyClip


def draw_live_hold(
    asked: UnitToDraw, clips: Sequence[AssemblyClip], studio: Studio
) -> AssemblyClip:
    """Keep the hold when a beat gives the moving shot more time."""
    (clip,) = clips
    output = studio.directory / f"{asked.unit.key}_live_hold.mp4"
    hold = float(asked.unit.options["hold"])
    window = replace(clip, duration=asked.seconds - hold)
    hold_first_frame(window, output, hold, hardware=studio.params.config.hardware.enabled)
    return replace(clip, path=output, duration=asked.seconds, input_seek=0.0, sound_margins=None)


def hold_first_frame(clip: AssemblyClip, output: Path, hold: float, *, hardware: bool) -> None:
    """Pad the selected window losslessly. The separate still can differ in framing and colour."""
    probe = ProbeCache().get(clip.path)
    plan = burst_encoding_plan(
        is_hdr=bool(probe.hdr_type),
        hardware_enabled=hardware,
        input_transfer=HdrTransfer(probe.hdr_type or "none"),
    )
    picture = f"tpad=start_mode=clone:start_duration={hold}" + get_colorspace_filter(
        plan.target_transfer
    )
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-ss", str(clip.input_seek), "-t", str(clip.duration), "-i", str(clip.path),
        "-map", "0:v:0", "-vf", picture,
    ]  # fmt: skip
    if probe.has_audio:
        seconds = clip.duration + hold
        # adelay can emit silence without timestamps. Give it a clock before atrim drops it.
        sound = (
            f"aresample=async=1:first_pts=0,adelay={round(hold * 1000)}:all=1,asetpts=N/SR/TB,"
            f"apad=whole_dur={seconds},atrim=duration={seconds}"
        )
        command += ["-map", "0:a:0", "-af", sound]
    append_encoding_args(command, plan, probe.has_audio, output)
    command = apply_hardware_encode(command, pixel_format=plan.pixel_format)
    subprocess.run(with_cpu_threads(command), capture_output=True, check=True)  # noqa: S603
