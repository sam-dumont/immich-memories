"""The run's photos and shared slots drawn again at the length the music's beat gave them.

The beat pass (`processing.beat_cuts`) moves a join by making the shot before it longer or
shorter. A photo's move is planned over its length, and a shared slot (#2468) is one file
of several shots, so either is drawn again at its new length rather than frozen or cut.
"""

from __future__ import annotations

import logging
import subprocess
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.probe_cache import ProbeCache

if TYPE_CHECKING:
    from pathlib import Path

    from immich_memories.generate import GenerationParams
    from immich_memories.processing.assembly_config import AssemblyClip, AssemblySettings

logger = logging.getLogger(__name__)

STILL_ERRORS = (OSError, subprocess.SubprocessError, RuntimeError, ValueError)
BEAT_STILLS_DIR = ".on-beat"


def slot_canvas(params: GenerationParams, settings: AssemblySettings) -> tuple[int, int]:
    """The canvas the film's shared slots are put together on."""
    from immich_memories.generate_canvas import resolve_generation_canvas

    canvas = resolve_generation_canvas(params)
    return settings.target_resolution or (canvas.width, canvas.height)


def with_film_rate(
    params: GenerationParams, prepared: list[AssemblyClip], probe_cache: ProbeCache
) -> GenerationParams:
    """The run with its film's frame rate, from the same prepared videos its stills followed."""
    from immich_memories.processing.ffmpeg_prober import film_frame_rate, probe_rate

    return replace(params, photo_fps=film_frame_rate(prepared, partial(probe_rate, probe_cache)))


def stills_at_film_rate(
    params: GenerationParams,
    assembly_clips: list,
    settings: AssemblySettings,
    probe_cache: ProbeCache | None,
) -> GenerationParams:
    """The run's params for a still drawn during assembly: the rate and transfer of the others.

    The film's other stills were rendered at them (#2475, #2709).
    """
    from immich_memories.processing.ffmpeg_prober import film_frame_rate, probe_rate

    transfer = settings.encoding_plan.target_transfer
    return replace(
        params,
        photo_fps=params.photo_fps
        or film_frame_rate(assembly_clips, partial(probe_rate, probe_cache or ProbeCache())),
        photo_transfer=None if transfer is HdrTransfer.NONE else transfer,
    )


class BeatStills:
    """The run's photos drawn again at the length the music's beat gave them (#2473).

    A photo's move is planned over its length, so a photo held longer or cut shorter is
    drawn again rather than frozen on its last frame or cut before its move ends. Each
    one is drawn from the picture its first render downloaded, into its own folder.
    """

    def __init__(
        self,
        params: GenerationParams,
        assembly_clips: list,
        output_dir: Path,
        settings: AssemblySettings,
        probe_cache: ProbeCache | None = None,
    ) -> None:
        from immich_memories.api.models import AssetType

        self.params = params
        self.clips = assembly_clips
        self.settings = settings
        self.folder = output_dir / BEAT_STILLS_DIR
        self._output_dir = output_dir
        self._probe_cache = probe_cache
        self._sources = {
            clip.asset.id: clip for clip in params.clips if clip.asset.type == AssetType.IMAGE
        }

    def can(self, clip: AssemblyClip) -> bool:
        """Whether the clip is one photo and nothing else. A shared slot and a drawn unit carry
        the id of their first photo, and drawing that one again would lose all the others."""
        alone = not clip.cells and clip.moments is None and not clip.is_title_screen
        return clip.is_photo and alone and clip.asset_id in self._sources

    def __call__(
        self, clip: AssemblyClip, *, slot_seconds: float | None = None
    ) -> AssemblyClip | None:
        """The photo at ``clip.duration``; one that shares a slot moves for ``slot_seconds``."""
        from immich_memories.generate_photos import downloaded_original, render_photo_as_clip

        source = self._sources.get(clip.asset_id) if clip.asset_id else None
        if source is None:
            return None
        self.folder.mkdir(parents=True, exist_ok=True)
        at_film_rate = stills_at_film_rate(
            self.params, self.clips, self.settings, self._probe_cache
        )
        try:
            return render_photo_as_clip(
                source,
                at_film_rate,
                self.folder,
                source_path=downloaded_original(source.asset, self._output_dir),
                duration_seconds=clip.duration,
                slot_seconds=slot_seconds,
            )
        except STILL_ERRORS as exc:
            logger.warning("%s could not be drawn at its beat length: %s", clip.asset_id, exc)
            return None


class BeatSlots:
    """The run's shared slots put together again, whole, at the length the beat gave them.

    Every photo in one is drawn again for that length, a video runs on past its window, and
    the slot is composed from them as the first time: its motion, its sound, its wash.
    """

    def __init__(self, stills: BeatStills, probe_cache: ProbeCache | None = None) -> None:
        self._stills = stills
        self._probe_cache = probe_cache

    def can(self, clip: AssemblyClip) -> bool:
        return clip.slot_timing is not None and all(
            self._stills.can(cell) for cell in clip.cells if cell.is_photo
        )

    def __call__(self, clip: AssemblyClip) -> AssemblyClip | None:
        from immich_memories.processing.ffmpeg_prober import FFmpegProber
        from immich_memories.processing.shared_slot_renderer import render_shared_slot

        was, settings = clip.slot_timing, self._stills.settings
        if was is None:
            return None
        longer = clip.duration - was.seconds
        cells = []
        for cell in clip.cells:
            if cell.is_photo:
                drawn = self._stills(cell, slot_seconds=clip.duration)
                if drawn is None:
                    return None
                cells.append(
                    replace(
                        cell,
                        path=drawn.path,
                        gain_map_hdr=drawn.gain_map_hdr,
                        rotation_override=drawn.rotation_override,
                        input_seek=0.0,
                    )
                )
            else:
                cells.append(replace(cell, duration=cell.duration + longer))
        prober = FFmpegProber(settings, probe_cache=self._probe_cache or ProbeCache())
        # WHY a folder per length: the film still plays the slot of before when this one fails.
        folder = self._stills.folder / f"shared-{clip.duration:.3f}"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            return render_shared_slot(
                cells,
                slot_canvas(self._stills.params, settings),
                prober.detect_max_framerate(self._stills.clips),
                settings,
                prober,
                folder,
                (was.opening, was.closing),
                was.entrance,
                seconds=clip.duration,
                there=was.there,
            )
        except STILL_ERRORS as exc:
            logger.warning(
                "The slot of %s could not be drawn at its beat length: %s", clip.asset_id, exc
            )
            return None
