"""Draws a planned speed ramp: a video of the film that runs up fast and slows down.

The unit says where: `options["keys"]` holds (second of the video, speed) pairs and
`options["opens"]` the second its shot opened at when they were made. Who chose them, and why,
is not this module's business.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import replace
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from immich_memories.generate_beat_redraws import slot_canvas, stills_at_film_rate
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.speed_ramp import Key, draw_ramp, fitted_keys, ramp_times

if TYPE_CHECKING:
    from immich_memories.generate_dynamic import Studio, UnitToDraw
    from immich_memories.processing.assembly_config import AssemblyClip

__all__ = ["draw_speed_ramp", "own_sound"]

# Sound plays where the speed is this close to normal, for this long at least.
_NORMAL = (0.93, 1.07)
_LEAST_HEARD = 0.65
_SOUND_FADE = 0.3
_FILM_FPS = 30


def draw_speed_ramp(
    asked: UnitToDraw, clips: Sequence[AssemblyClip], studio: Studio
) -> AssemblyClip:
    """The shot at the speeds of its unit, as one clip with its own sound."""
    (clip,) = clips
    options = asked.unit.options
    rate = stills_at_film_rate(studio.params, list(clips), studio.settings, None).photo_fps
    fps = float(rate or _FILM_FPS)
    # The clip starts some way before the shot opens.
    shift = clip.input_seek - float(options["opens"])
    keys = [(float(second) + shift, float(speed)) for second, speed in options["keys"]]
    last = clip.input_seek + clip.duration + clip.tail_reach
    fitted = fitted_keys(keys, asked.seconds, clip.input_seek, last, fps)
    if fitted is None:
        raise ValueError("The ramp doesn't fit in the time or the footage of its shot")
    lasts = min(asked.seconds, len(ramp_times(fitted, fps)[0]) / fps)
    # An ending or a card plays on from the shot's last picture.
    if last - fitted[-1][0] > 1 / fps:
        fitted = (*fitted, (last, 1.0))
    picture = studio.directory / f"{asked.unit.key}_ramp_picture.mp4"
    draw_ramp(clip.path, fitted, picture, fps=fps, fits=slot_canvas(studio.params, studio.settings))
    return replace(clip, path=_with_sound(clip.path, fitted, picture, fps), duration=lasts)


def own_sound(speeds: np.ndarray, fps: float) -> list[tuple[int, int]]:
    """The stretches of frames, first and past the last, where the video's own sound plays."""
    normal = (speeds > _NORMAL[0]) & (speeds < _NORMAL[1])
    stretches, at = [], 0
    for plays, frames in groupby(normal):
        until = at + len(list(frames))
        if plays and until - at >= _LEAST_HEARD * fps:
            stretches.append((at, until))
        at = until
    return stretches


def _with_sound(clip: Path, keys: Sequence[Key], picture: Path, fps: float) -> Path:
    """The drawn picture with the clip's sound under its normal speed; itself without any."""
    at, speeds = ramp_times(keys, fps)
    heard = own_sound(speeds, fps)
    if not heard or not ProbeCache().get(clip).has_audio:
        return picture
    parts = []
    for number, (first, past) in enumerate(heard):
        seconds = (past - first) / fps
        fades = [f"afade=t=in:d={_SOUND_FADE}"] if first else []
        if past < len(speeds):
            fades.append(f"afade=t=out:st={seconds - _SOUND_FADE:.4f}:d={_SOUND_FADE}")
        steps = [
            "aresample=48000:async=1:first_pts=0",
            f"atrim=start={at[first]:.4f}:duration={seconds:.4f}",
            "asetpts=PTS-STARTPTS",
            *fades,
            f"adelay={round(first / fps * 1000)}:all=1",
            # WHY: a delayed sound reaches the mix without times, and one that only starts later
            # then plays at no time at all.
            "asetpts=N/SR/TB",
        ]
        parts.append(f"[0:a:0]{','.join(steps)}[s{number}]")
    names = "".join(f"[s{number}]" for number in range(len(heard)))
    mixed = f"{names}amix=inputs={len(heard)}:normalize=0,apad=whole_dur={len(at) / fps:.4f}[sound]"
    output = picture.with_name(picture.name.replace("_picture", ""))
    subprocess.run(  # noqa: S603 - fixed argv, no shell
        with_cpu_threads(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(clip), "-i", str(picture)]
            + ["-filter_complex", ";".join([*parts, mixed]), "-map", "1:v:0", "-map", "[sound]"]
            + ["-c:v", "copy", "-c:a", "aac", "-b:a", "256k", str(output)]
        ),
        check=True,
        capture_output=True,
    )
    picture.unlink()
    return output
