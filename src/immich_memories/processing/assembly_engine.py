"""Core assembly engine for multi-clip video assembly.

Orchestrates scalable and strategy-based assembly pipelines.
Includes assembly context building (resolution, HDR, colorspace resolution).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from immich_memories.i18n import resolve_film_locale
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TransitionType,
)
from immich_memories.processing.clip_encoder import ClipEncoder
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.ffmpeg_runner import AssemblyContext
from immich_memories.processing.film_timeline import (
    film_parts,
    fit_finished_film,
    lay_out,
    measure_film_timeline,
)
from immich_memories.processing.hdr_utilities import (
    detect_color_primaries,
    get_clip_hdr_types,
    get_colorspace_filter,
)
from immich_memories.processing.join_places import with_places
from immich_memories.processing.join_policy import (
    CUT,
    DIP,
    FADE,
    clip_facts,
    describe_joins,
    fit_joins,
    smart_join,
)
from immich_memories.processing.join_spares import with_spare_pictures
from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.streaming_assembler import streaming_assemble_full
from immich_memories.processing.streaming_frame_decoder import ClipGaveNoFrames, source_properties

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Assembly context building
# ---------------------------------------------------------------------------


def resolve_target_resolution(
    settings: AssemblySettings,
    prober: FFmpegProber,
    clips: list[AssemblyClip],
) -> tuple[int, int]:
    """Resolve target resolution from settings, auto-detection, or config default."""
    if settings.target_resolution:
        target_w, target_h = settings.target_resolution
        logger.info(f"Using specified resolution {target_w}x{target_h}")
    elif settings.auto_resolution:
        target_w, target_h = prober.detect_best_resolution(clips)
    elif settings.default_resolution:
        target_w, target_h = settings.default_resolution
        logger.info(f"Using config resolution {target_w}x{target_h}")
        target_w, target_h = _swap_if_portrait(prober, clips, target_w, target_h)
    else:
        raise ValueError(
            "No resolution configured: set target_resolution, enable auto_resolution, "
            "or provide default_resolution on AssemblySettings"
        )
    return target_w, target_h


def _swap_if_portrait(
    prober: FFmpegProber,
    clips: list[AssemblyClip],
    target_w: int,
    target_h: int,
) -> tuple[int, int]:
    """Swap width/height if majority of clips are portrait."""
    portrait = sum(bool((r := prober.get_video_resolution(c.path)) and r[1] > r[0]) for c in clips)
    if portrait > len(clips) // 2 and target_w > target_h:
        target_w, target_h = target_h, target_w
        logger.info(f"Detected portrait orientation, swapping to {target_w}x{target_h}")
    return target_w, target_h


def create_assembly_context(
    settings: AssemblySettings,
    prober: FFmpegProber,
    clips: list[AssemblyClip],
    target_w: int | None = None,
    target_h: int | None = None,
    announce_mixed_hdr: bool = True,
    *,
    target_fps: int | None = None,
) -> AssemblyContext:
    """Create an AssemblyContext with resolved HDR, pixel format, and colorspace.

    Title backgrounds and inserts build their own context for the same film; they pass
    `announce_mixed_hdr=False` so the film says it once.
    """
    if target_w is None or target_h is None:
        target_w, target_h = resolve_target_resolution(settings, prober, clips)

    plan = settings.encoding_plan
    pix_fmt = plan.pixel_format
    target_fps = target_fps or prober.detect_max_framerate(clips)
    hdr_type = plan.target_transfer.value if plan.hdr else "sdr"

    # WHY: direct/standalone plans have no source provenance. Always inspect the
    # actual clips so an HDR source cannot be relabeled SDR without conversion.
    source_probe_cache = getattr(prober, "probe_cache", None)
    clip_hdr_types = (
        get_clip_hdr_types(clips, probe_cache=source_probe_cache)
        if isinstance(source_probe_cache, ProbeCache)
        else get_clip_hdr_types(clips)
    )
    clip_primaries: list[str | None] = []
    if plan.hdr:
        for clip in clips:
            clip_primaries.append(
                detect_color_primaries(clip.path, probe_cache=source_probe_cache)
                if isinstance(source_probe_cache, ProbeCache)
                else detect_color_primaries(clip.path)
            )
    else:
        clip_primaries = [None] * len(clips)

    unique_types = {t for t in clip_hdr_types if t is not None}
    if announce_mixed_hdr and len(unique_types) > 1:
        logger.warning(
            f"Mixed HDR content detected: {unique_types} - converting all to {hdr_type.upper()}"
        )

    colorspace_filter = get_colorspace_filter(hdr_type)

    return AssemblyContext(
        target_w=target_w,
        target_h=target_h,
        pix_fmt=pix_fmt,
        hdr_type=hdr_type,
        clip_hdr_types=clip_hdr_types,
        clip_primaries=clip_primaries,
        colorspace_filter=colorspace_filter,
        target_fps=target_fps,
        fade_duration=settings.effective_transition_duration,
        decode_capabilities=settings.decode_capabilities,
    )


# ---------------------------------------------------------------------------
# Assembly engine
# ---------------------------------------------------------------------------


def _join_for_mode(mode: TransitionType, before: AssemblyClip, after: AssemblyClip) -> str:
    if mode == TransitionType.CUT:
        return CUT
    if mode == TransitionType.CROSSFADE:
        return FADE
    if mode == TransitionType.DIP:
        return DIP
    return smart_join(clip_facts(before), clip_facts(after))


def decide_transitions(
    clips: list[AssemblyClip], mode: TransitionType, duration: float = 0.5
) -> list[str]:
    """The join at every boundary: a clip's own outgoing join, else the mode's.

    Reads only the clips, so the same cut gets the same joins on every path.
    """
    if duration <= 0:
        return [CUT] * max(0, len(clips) - 1)
    return [
        before.outgoing_transition or _join_for_mode(mode, before, after)
        for before, after in zip(clips, clips[1:], strict=False)
    ]


class AssemblyEngine:
    """Orchestrates multi-clip video assembly with transitions."""

    def __init__(
        self,
        settings: AssemblySettings,
        prober: FFmpegProber,
        encoder: ClipEncoder,
    ) -> None:
        self.settings = settings
        self.prober = prober
        self.encoder = encoder

    def assemble_scalable(
        self,
        clips: list[AssemblyClip],
        output_path: Path,
        progress_callback: Callable[[float, str], None] | None = None,
        frame_preview_callback: Callable[[bytes], None] | None = None,
    ) -> Path:
        """Assemble clips via streaming frame blender. Constant memory.

        Decodes one clip at a time, blends crossfade transitions with numpy,
        and pipes frames to a single FFmpeg encode process. Memory stays
        constant regardless of clip count (~550 MB at 4K).
        """
        if not clips:
            raise ValueError("No clips to assemble")
        if len(clips) == 1 and not (
            self.settings.add_date_overlay or self.settings.add_place_overlay
        ):
            return self._assemble_single_clip(clips[0], output_path)

        # Resolve target resolution ONCE for all clips — prevents each chunk
        # from auto-detecting a different resolution/orientation
        target_w, target_h = resolve_target_resolution(self.settings, self.prober, clips)
        saved_res = self.settings.target_resolution
        saved_auto = self.settings.auto_resolution
        self.settings.target_resolution = (target_w, target_h)
        self.settings.auto_resolution = False
        try:
            return self._assemble_scalable_inner(
                clips,
                output_path,
                progress_callback,
                target_w,
                target_h,
                frame_preview_callback,
            )
        finally:
            self.settings.target_resolution = saved_res
            self.settings.auto_resolution = saved_auto

    def _assemble_scalable_inner(
        self,
        clips: list[AssemblyClip],
        output_path: Path,
        progress_callback: Callable[[float, str], None] | None,
        target_w: int,
        target_h: int,
        frame_preview_callback: Callable[[bytes], None] | None = None,
    ) -> Path:
        transitions = self.get_transition_types(clips).copy()
        while True:
            try:
                return self._assemble_sequence(
                    clips,
                    transitions,
                    output_path,
                    progress_callback,
                    (target_w, target_h),
                    frame_preview_callback,
                )
            except ClipGaveNoFrames as dead:
                still = self._still_for_dead_clip(clips[dead.index], dead)
                if still is not None:
                    clips = [*clips[: dead.index], still, *clips[dead.index + 1 :]]
                    continue
                if clips[dead.index].instead:
                    clips, transitions = self._with_own_shots(clips, transitions, dead)
                    continue
                clips, transitions = self._without_dead_clip(clips, transitions, dead)

    def _aspect_of(self, clip: AssemblyClip) -> float | None:
        size, _ = source_properties(clip.path, self.prober.probe_cache)
        if size is None:
            return None
        width, height = size[::-1] if clip.rotation_override in {90, 270} else size
        return width / height

    def _report_units_not_shown(self, clips: list[AssemblyClip]) -> None:
        units = self.settings.unit_lengths
        # One that gave no frame already said so.
        lost = 0 if units is None else units.not_shown(clips) - len(self.settings.undrawn)
        if lost > 0:
            logger.warning(
                "%d of the film's planned effects were drawn but are not in it: other pictures "
                "play in their place",
                lost,
            )

    def _still_for_dead_clip(
        self, clip: AssemblyClip, dead: ClipGaveNoFrames
    ) -> AssemblyClip | None:
        """A Live Photo's own still for the slot its dead motion held, or None (#2827).

        The still keeps the clip's length, date, place and transition, so the timeline,
        music and captions don't move (#2679). One try per picture: a still that gives
        no frame either lets the picture leave.
        """
        stand_in = self.settings.stand_in
        if stand_in is None or clip.is_photo or clip.is_title_screen:
            self.settings.stood_in.pop(clip.asset_id, None)
            return None
        rendered = stand_in(clip)
        if rendered is None:
            return None
        still = replace(
            clip,
            path=rendered.path,
            is_photo=True,
            gain_map_hdr=rendered.gain_map_hdr,
            rotation_override=rendered.rotation_override,
            input_seek=0.0,
            has_music=False,
        )
        logger.warning(
            "%s decoded to no frame (%s); its picture plays as its still for the same %.1f s",
            clip.path.name,
            dead.why,
            clip.duration,
        )
        self.settings.stood_in[clip.asset_id] = still
        return still

    def _with_own_shots(
        self, clips: list[AssemblyClip], transitions: list[str], dead: ClipGaveNoFrames
    ) -> tuple[list[AssemblyClip], list[str]]:
        """The sequence with the shots a dead drawn unit stood for, at their own lengths."""
        unit = clips[dead.index]
        logger.warning(
            "%s decoded to no frame (%s); its shots play plainly", unit.path.name, dead.why
        )
        shots = list(unit.instead)
        self.settings.undrawn[unit.asset_id] = unit.instead
        inside = decide_transitions(
            shots, self.settings.transition, self.settings.effective_transition_duration
        )
        before, after = transitions[: dead.index], transitions[dead.index :]
        return [*clips[: dead.index], *shots, *clips[dead.index + 1 :]], [*before, *inside, *after]

    def _without_dead_clip(
        self, clips: list[AssemblyClip], transitions: list[str], dead: ClipGaveNoFrames
    ) -> tuple[list[AssemblyClip], list[str]]:
        """The sequence without a clip that decoded to no frame, which leaves the film.

        Holding the frame before it for its whole length froze the film (#2824); a
        clip that can't render leaves and the film gets shorter (#2679). A title card
        has no stand-in, and a film with no content left has nothing to show: both stop.
        """
        clip = clips[dead.index]
        content = sum(1 for each in clips if not each.is_title_screen)
        if clip.is_title_screen or content <= 1:
            raise dead
        logger.warning(
            "%s decoded to no frame (%s); it leaves the film, which runs about %.1f s shorter",
            clip.path.name,
            dead.why,
            clip.duration,
        )
        self.settings.undecodable_clips.append(clip)
        # The transition into the dropped clip now leads into the one after it.
        transitions = transitions.copy()
        del transitions[min(dead.index, len(transitions) - 1)]
        return clips[: dead.index] + clips[dead.index + 1 :], transitions

    def _assemble_sequence(
        self,
        clips: list[AssemblyClip],
        transitions: list[str],
        output_path: Path,
        progress_callback: Callable[[float, str], None] | None,
        target: tuple[int, int],
        frame_preview_callback: Callable[[bytes], None] | None,
    ) -> Path:
        target_w, target_h = target
        transitions = self._validate_fade_transitions(
            transitions, [c.duration for c in clips], self.settings.effective_transition_duration
        )

        fps = self.prober.detect_max_framerate(clips)
        fade_duration = self.settings.effective_transition_duration
        fitted = fit_finished_film(
            clips,
            transitions,
            fade_duration,
            requested=self.settings.requested_duration,
            fps=fps,
            certified=self.settings.certified_live_ids,
        )
        if fitted is not clips and self.settings.film_timeline is not None:
            self.settings.film_timeline = measure_film_timeline(fitted, self.settings.title_screens)
        clips = with_spare_pictures(
            fitted, transitions, fps, int(fade_duration * fps), self.settings.still_lengths
        )
        # A join can redraw an SDR photo in the film's HDR transfer. Probe the new files
        # so the decoder doesn't convert those colours a second time.
        ctx = create_assembly_context(
            self.settings, self.prober, clips, target_w, target_h, target_fps=fps
        )
        clips = with_places(clips, target_w / target_h, ctx.target_fps, self._aspect_of)
        self._report_units_not_shown(clips)
        from immich_memories.audio.mixer import music_mute_windows

        # The engine is the only place the FINAL sequence (titles included)
        # and its transitions coexist — the music phase runs later (#466).
        self.settings.music_mute_windows = music_mute_windows(
            clips, transitions, fade_duration, fps=ctx.target_fps
        )
        self.settings.shot_times, _ = lay_out(clips, transitions, fade_duration, ctx.target_fps)
        laid_out = self.settings.drawn_effects
        shown = {u.key: len(u.pictures) for u in laid_out.plan.units} if laid_out else {}
        self.settings.film_parts = film_parts(
            clips, transitions, fade_duration, ctx.target_fps, shown
        )
        self.settings.note_sound_times(clips)
        plan = self.settings.encoding_plan
        if plan.hdr:
            logger.info("Streaming %s HDR assembly with %s", ctx.hdr_type.upper(), plan.encoder)
        else:
            logger.info("Streaming SDR assembly with %s", plan.encoder)

        logger.info(f"Streaming assembly: {len(clips)} clips at {target_w}x{target_h}")

        def record_effective_plan(effective_plan) -> None:
            self.settings.encoding_plan = effective_plan

        caption_locale = self.settings.caption_locale
        if caption_locale is None and self.settings.title_screens:
            caption_locale = self.settings.title_screens.locale

        streaming_assemble_full(
            clips=clips,
            transitions=transitions,
            output_path=output_path,
            width=target_w,
            height=target_h,
            fps=ctx.target_fps,
            fade_duration=fade_duration,
            encoding_plan=plan,
            ctx=ctx,
            normalize_audio=self.settings.normalize_clip_audio,
            privacy_mode=self.settings.privacy_mode,
            date_overlay=self.settings.add_date_overlay,
            place_overlay=self.settings.add_place_overlay,
            caption_locale=resolve_film_locale(caption_locale),
            scale_mode=self.settings.scale_mode,
            progress_callback=progress_callback,
            frame_preview_callback=frame_preview_callback,
            probe_cache=self.prober.probe_cache,
            effective_plan_callback=record_effective_plan,
            captured_at=self.settings.captured_at,
            dip_color=(
                self.settings.title_screens.fade_color if self.settings.title_screens else "white"
            ),
            straight_fades=(
                self.settings.soft_look.straight_fades(clips, transitions)
                if self.settings.soft_look
                else frozenset()
            ),
        )
        return output_path

    def _assemble_single_clip(self, clip: AssemblyClip, output_path: Path) -> Path:
        """Encode a single clip under the resolved final-output plan."""
        [clip] = fit_finished_film(
            [clip],
            (),
            0.0,
            requested=self.settings.requested_duration,
            certified=self.settings.certified_live_ids,
        )
        self.settings.shot_times, _ = lay_out([clip], (), 0.0)
        self.settings.film_parts = film_parts([clip], (), 0.0)
        self.settings.note_sound_times([clip])
        target_resolution = resolve_target_resolution(self.settings, self.prober, [clip])
        effective_plan = self.encoder.encode_single_clip(
            clip,
            output_path,
            target_resolution=target_resolution,
        )
        if effective_plan is not None:  # compatibility with injected encoders
            self.settings.encoding_plan = effective_plan
        return output_path

    def get_transition_types(self, clips: list[AssemblyClip]) -> list[str]:
        """Get the transition type for each clip boundary."""
        if self.settings.predecided_transitions:
            return self.settings.predecided_transitions
        return decide_transitions(
            clips, self.settings.transition, self.settings.effective_transition_duration
        )

    def _validate_fade_transitions(
        self,
        transitions: list[str],
        clip_durations: list[float],
        fade: float,
    ) -> list[str]:
        """The transitions, each shortened to what its two clips can give it.

        A long fade between clips too short for it plays as a fade, and any join
        that still doesn't fit is a cut. Works on a copy: the list may be the
        settings' own predecided one, and a downgrade written into it took the
        fades from every later film (#2348).
        """
        fitted = fit_joins(transitions, clip_durations, fade)
        for i, (kind, kept) in enumerate(zip(transitions, fitted, strict=True)):
            if kept != kind:
                logger.warning(
                    f"Transition {i}: {kind} plays as {kept} - durations too short "
                    f"({clip_durations[i]:.2f}s, {clip_durations[i + 1]:.2f}s)"
                )
        logger.info("Transitions: %s", describe_joins(fitted))
        return fitted
