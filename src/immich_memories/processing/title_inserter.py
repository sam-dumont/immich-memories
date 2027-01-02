"""Title screen insertion: generation, dividers, and assemble_with_titles."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.ending_timing import ending_borrow
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    TransitionType,
)
from immich_memories.processing.drawn_joins import OUT_OF_TITLE, DrawnJoin
from immich_memories.processing.encoding_plan import intermediate_encoding_plan
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.join_policy import CUT, describe_joins
from immich_memories.processing.join_spares import with_photos_moving
from immich_memories.processing.map_move_timing import map_move_timing_of
from immich_memories.processing.picture_cards import Backdrops, PictureCards
from immich_memories.processing.scaling_utilities import aggregate_mood_from_clips
from immich_memories.processing.soft_look import BLUR
from immich_memories.processing.title_background_renderer import TitleBackgroundRenderer
from immich_memories.processing.title_divider_planner import TitleDividerPlanner
from immich_memories.progress_text import Stage, coded
from immich_memories.titles.trip_stops import map_name

if TYPE_CHECKING:
    from immich_memories.titles.generator import GeneratedScreen

logger = logging.getLogger(__name__)

# Type alias for the assemble callback
AssembleFn = Callable[
    [list[AssemblyClip], Path, Callable[[float, str], None] | None],
    Path,
]

_BORROW_SECONDS = 0.5

# Where each stage of assemble_with_titles starts on its 0-1 progress scale. Each stage
# reports inside its own band, so the fraction only moves forward (#2694).
_CARDS_PLANNED = 0.05
_TITLE_END = 0.35
_ENDING_START = 0.45
_ENCODE_START = 0.50


def title_borrow(clip_duration: float) -> float:
    """Seconds a content-backed title plays from the clip it opens on.

    The title deblurs out of the first clip's opening half-second in slow
    motion, so that clip holds that much less on screen. A clip too short to
    spare it keeps it all.
    The timeline preview uses the same rule, so the film it promises is the one
    assembly renders.
    """
    return _BORROW_SECONDS if clip_duration > _BORROW_SECONDS + 1.0 else 0.0


def _title_clip(
    title: GeneratedScreen, first: AssemblyClip, *, into_its_clip: bool
) -> AssemblyClip:
    join = None
    if title.words is not None:
        join = DrawnJoin(OUT_OF_TITLE, first.asset_id, {"words": title.words})
    return AssemblyClip(
        path=title.path,
        duration=title.duration,
        date=None,
        asset_id="title_screen",
        is_title_screen=True,
        shows_map=not into_its_clip,
        # WHY: the title deblurs into its clip, so the deblur IS the
        # transition; a trip map fades into the film like any card.
        outgoing_transition=CUT if into_its_clip else None,
        drawn_join=join,
    )


def _opens_on_a_map(titles: TitleScreenSettings) -> bool:
    is_trip = getattr(titles, "memory_type", None) == "trip"
    return bool(is_trip and titles.trip_locations and titles.trip_title_text)


def _in_band(
    progress: Callable[[float, str], None] | None, start: float, end: float
) -> Callable[[float, str], None]:
    """A stage's own 0-1 progress, inside its part of the whole."""

    def report(share: float, message: str) -> None:
        if progress:
            progress(start + (end - start) * share, message)

    return report


class TitleInserter:
    """Inserts title screens, month/year dividers, and location cards into clip lists."""

    def __init__(self, settings: AssemblySettings, prober: FFmpegProber) -> None:
        self.settings = settings
        self.prober = prober
        self.background_renderer = TitleBackgroundRenderer(settings, prober)
        self._certified_intervals = settings.certified_content_intervals.copy()
        # Seconds the title (head) and ending (tail) play from a clip, which the
        # clip itself therefore no longer plays.
        self._borrowed: dict[str, tuple[float, float]] = {}

    def _validate_certified_content(self, clips: list[AssemblyClip]) -> None:
        """Check source identity and exact extracted length after title composition."""
        for asset_id, interval in self._certified_intervals.items():
            if (
                not isinstance(asset_id, str)
                or not asset_id
                or len(interval) != 2
                or any(
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    for value in interval
                )
                or not 0 <= interval[0] < interval[1]
            ):
                raise ValueError("Invalid certified editorial Live assembly interval")
            matches = [clip for clip in clips if clip.asset_id == asset_id]
            if len(matches) != 1 or matches[0].is_title_screen:
                raise ValueError("Certified editorial Live source was lost or duplicated by titles")
            clip = matches[0]
            head, tail = self._borrowed.get(asset_id, (0.0, 0.0))
            if (
                isinstance(clip.duration, bool)
                or not math.isfinite(clip.duration)
                or not math.isclose(clip.duration, interval[1] - interval[0] - head - tail)
                # The clip plays its merged material from the certified start (#3094).
                or not math.isclose(clip.input_seek, interval[0] + head)
            ):
                raise ValueError(
                    "Certified editorial Live interval changed during title composition"
                )

    def _assemble_certified_content(
        self,
        clips: list[AssemblyClip],
        output_path: Path,
        assemble_fn: AssembleFn,
        progress_callback: Callable[[float, str], None] | None,
    ) -> Path:
        self._validate_certified_content(clips)
        return assemble_fn(clips, output_path, progress_callback)

    def _on_the_beat(self, clips: list[AssemblyClip]) -> list[AssemblyClip]:
        """The clips at the lengths that land the film's joins on the music's beat (#2473).

        WHY before anything is borrowed: the title and the ending play frames of the
        first and last clips, so those clips must already be at their final length.
        """
        if not self.settings.beat_times:
            return clips
        from immich_memories.processing.beat_layout import drawn_in_full, lengths_on_the_beat

        timed = lengths_on_the_beat(clips, self.settings, self.prober.detect_max_framerate(clips))
        timed = drawn_in_full(timed, self.settings)
        for old, new in zip(clips, timed, strict=True):
            if new.duration != old.duration and old.asset_id in self._certified_intervals:
                # The beat's new length is the one the rest of composition must keep.
                start = self._certified_intervals[old.asset_id][0]
                self._certified_intervals[old.asset_id] = (start, start + new.duration)
        if self.settings.film_timeline is not None and timed != clips:
            from immich_memories.processing.film_timeline import measure_film_timeline
            from immich_memories.processing.timeline_preview import film_sequence

            titles = self.settings.title_screens
            self.settings.film_timeline = measure_film_timeline(
                film_sequence(timed, titles), titles
            )
        return timed

    def _with_photos_moving(
        self, sequence: list[AssemblyClip], behind: dict[int, float], fps: float
    ) -> list[AssemblyClip]:
        """The planned film with each photo drawn once, as long as anything shows of it, and held
        to that drawing."""
        titles = self.settings.title_screens
        shots = [clip for clip in sequence if not clip.is_title_screen]
        if titles is None or not shots:
            return sequence
        over_pictures = titles.fade_color == BLUR and not _opens_on_a_map(titles)
        moving = with_photos_moving(
            sequence,
            fps,
            self.settings.still_lengths,
            behind=behind,
            # The title shows what comes before the part of the first shot it leaves to the film.
            opening=titles.title_duration - title_borrow(shots[0].duration) if over_pictures else 0,
            plays_on=self._ending_plays_on(shots[-1]) if titles.show_ending_screen else 0.0,
            screens=self.settings.slot_lengths,
        )
        for was, now in zip(sequence, moving, strict=True):
            if now is not was and now.asset_id in self._certified_intervals:
                # Its file now opens with pictures from before its own time.
                start = now.input_seek
                self._certified_intervals[now.asset_id] = (start, start + now.duration)
        return moving

    def _ending_plays_on(self, last: AssemblyClip) -> float:
        """Seconds past the last clip's end an ending over its own picture shows.

        An ending with a colour slows its picture down until the colour covers it.
        """
        titles = self.settings.title_screens
        if titles is None or titles.fade_color != BLUR:
            return 0.0
        return max(0.0, titles.ending_duration - ending_borrow(last.duration))

    def _borrow(self, asset_id: str, *, head: float = 0.0, tail: float = 0.0) -> None:
        was_head, was_tail = self._borrowed.get(asset_id, (0.0, 0.0))
        self._borrowed[asset_id] = (was_head + head, was_tail + tail)

    def _trim_first_clip(
        self, clips: list[AssemblyClip], trim_seconds: float, *, shown: bool = False
    ) -> None:
        """Trim seconds from the start of the first clip, which the title plays in slow motion, or
        which are still `shown` under the join out of it."""
        if not clips or trim_seconds <= 0:
            return
        self._borrow(clips[0].asset_id, head=trim_seconds)
        clips[0] = self._trimmed(clips[0], trim_seconds, shown=shown)

    @staticmethod
    def _trimmed(first: AssemblyClip, trim_seconds: float, *, shown: bool) -> AssemblyClip:
        # WHY replace(): AssemblyClip carries sixteen fields and rebuilding
        # it by hand copied eight, silently dropping a user-set
        # rotation_override, the has_music flag the ducking pass depends on,
        # is_photo and the planned outgoing_transition. Trimming
        # a clip should change its start and its length, nothing else.
        return replace(
            first,
            duration=first.duration - trim_seconds,
            # From where it started: a Live clip already starts inside its material.
            input_seek=first.input_seek + trim_seconds,
            head_reach=first.head_reach + (trim_seconds if shown else 0.0),
        )

    def _build_title_config(
        self,
        title_settings: Any,
        target_w: int,
        target_h: int,
        fps: int,
    ) -> Any:
        """Build TitleScreenConfig from assembly parameters."""
        from immich_memories.titles import TitleScreenConfig

        orientation = "portrait" if target_h > target_w else "landscape"
        max_dim = max(target_w, target_h)
        resolution_tier = "4k" if max_dim >= 2160 else "1080p" if max_dim >= 1080 else "720p"
        logger.info(
            f"Generating title screens ({target_w}x{target_h}, "
            f"{'HDR' if self.settings.encoding_plan.hdr else 'SDR'}, {fps}fps)"
        )
        return TitleScreenConfig(
            enabled=True,
            title_duration=title_settings.title_duration,
            month_divider_duration=title_settings.month_divider_duration,
            ending_duration=title_settings.ending_duration,
            map_move=map_move_timing_of(title_settings),
            locale=title_settings.locale,
            style_mode=title_settings.style_mode,
            style_seed=title_settings.style_seed,
            fade_color=title_settings.fade_color,
            show_month_dividers=title_settings.show_month_dividers,
            month_divider_threshold=title_settings.month_divider_threshold,
            animated_background=title_settings.animated_background,
            cpu_title_motion=title_settings.cpu_title_motion,
            orientation=orientation,
            resolution=resolution_tier,
            resolution_width=target_w,
            resolution_height=target_h,
            fps=float(fps),
            # Every card is decoded again by the assembly: an intermediate (#2709).
            encoding_plan=intermediate_encoding_plan(self.settings.encoding_plan),
            title_override=title_settings.title_override,
            subtitle_override=title_settings.subtitle_override,
            memory_type=title_settings.memory_type,
            hemisphere=getattr(title_settings, "hemisphere", None),
            map_ground=title_settings.map_ground,
        )

    def _decide_transitions_for_final_clips(self, clips: list[AssemblyClip]) -> list[str]:
        """Pre-decide transitions for the full clip list (title + content + ending).

        WHY: the assembler's get_transition_types rebuilds AssemblyContext
        from the full clip list, which shifts HDR type indices when title
        screens are inserted. By pre-deciding here, the assembler uses
        predecided_transitions directly and never rebuilds the context.

        The configured mode and explicit outgoing transitions match ordinary assembly.
        """
        from immich_memories.processing.assembly_engine import decide_transitions

        return decide_transitions(
            clips, self.settings.transition, self.settings.effective_transition_duration
        )

    def _generate_ending(
        self,
        clips: list[AssemblyClip],
        final_clips: list[AssemblyClip],
        generator: Any,
        title_output_dir: Path,
        target_w: int,
        target_h: int,
        detected_fps: int,
        hdr_type: str | None,
        progress_callback: Callable[[float, str], None] | None,
    ) -> None:
        """The last clip gives its end to the ending, which plays on from there."""
        if progress_callback:
            progress_callback(_ENDING_START, coded(Stage.RENDER_ENDING))
        tail = ending_borrow(clips[-1].duration)
        ending_clip = self.background_renderer.render_last_clip(
            clips,
            title_output_dir,
            target_w,
            target_h,
            detected_fps,
            hdr_type,
            seconds=tail,
            plays_on=min(self._ending_plays_on(clips[-1]), clips[-1].tail_reach),
        )

        def _ending_frame_progress(frame: int, total: int) -> None:
            if progress_callback:
                share = min(1.0, frame / max(total, 1))
                progress_callback(
                    _ENDING_START + (_ENCODE_START - _ENDING_START) * share,
                    coded(Stage.RENDER_ENDING, frame=frame, frames=total),
                )

        ending_screen = generator.generate_ending_screen(
            content_clip_path=ending_clip, frame_progress=_ending_frame_progress
        )
        # WHY: the last clip cuts to the ending, which starts on the frame after its last.
        # Its sound isn't cut there: it runs on under the ending, to its own end.
        if final_clips and not final_clips[-1].is_title_screen:
            last = final_clips[-1]
            tail = tail if ending_clip else 0.0
            self._borrow(last.asset_id, tail=tail)
            # Same here: the hand-built copy also lost the clip's place, so a
            # cut ending on a located clip dropped its caption.
            final_clips[-1] = replace(
                last,
                duration=last.duration - tail,
                sound_tail=tail,
                outgoing_transition="cut",
            )
        final_clips.append(
            AssemblyClip(
                path=ending_screen.path,
                duration=ending_screen.duration,
                date=None,
                asset_id="ending_screen",
                is_title_screen=True,
            )
        )
        logger.info(f"Generated ending screen: {ending_screen.path}")

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    def _resolve_assembly_params(
        self, clips: list[AssemblyClip]
    ) -> tuple[int, int, int, str | None]:
        """Resolve target resolution, fps, and HDR type using the assembler's logic."""
        from immich_memories.processing.assembly_engine import (
            create_assembly_context,
            resolve_target_resolution,
        )

        target_w, target_h = resolve_target_resolution(self.settings, self.prober, clips)
        detected_fps = self.prober.detect_max_framerate(clips)
        ctx = create_assembly_context(
            self.settings, self.prober, clips, target_w, target_h, announce_mixed_hdr=False
        )
        hdr_type = ctx.hdr_type if self.settings.encoding_plan.hdr else None
        return target_w, target_h, detected_fps, hdr_type

    def _opening_title(
        self,
        clips: list[AssemblyClip],
        generator: Any,
        title_settings: Any,
        title_output_dir: Path,
        canvas: tuple[int, int, int, str | None],
        progress_callback: Callable[[float, str], None] | None,
    ) -> tuple[Any, bool, Path | None]:
        """A trip map or the standard opening; only the standard one is content-backed."""
        target_w, target_h, detected_fps, hdr_type = canvas
        trip_map = _opens_on_a_map(title_settings)
        stage = Stage.RENDER_TRIP_MAP if trip_map else Stage.RENDER_TITLE
        if progress_callback:
            progress_callback(_CARDS_PLANNED, coded(stage))

        def _frame_progress(frame: int, total: int) -> None:
            if progress_callback:
                share = min(1.0, frame / max(total, 1))
                progress_callback(
                    _CARDS_PLANNED + (_TITLE_END - _CARDS_PLANNED) * share,
                    coded(stage, frame=frame, frames=total),
                )

        if trip_map:
            # Only a trip that was recorded as a journey shows its way: any other flies to its
            # first place.
            opening = title_settings.trip_opening
            recorded = title_settings.trip_way if opening else None
            names = getattr(title_settings, "trip_location_names", None) or []
            title_screen = generator.generate_trip_map_screen(
                locations=title_settings.trip_locations,
                title_text=title_settings.trip_title_text,
                home_lat=getattr(title_settings, "home_lat", None),
                home_lon=getattr(title_settings, "home_lon", None),
                location_names=[map_name(name) for name in names] if opening else names or None,
                frame_progress=_frame_progress,
                way=recorded and recorded.whole,
                opening=opening,
                told=recorded and recorded.told(title_settings.locale),
                still=title_settings.trip_still,
            )
            logger.info(f"Generated trip map intro: {title_screen.path}")
            return title_screen, False, None  # trip maps don't use content-backed

        # WHY exactly the borrowed half-second: the title plays the whole
        # pre-render and the clip resumes on the frame after its last.
        backdrop = None
        if title_settings.fade_color == BLUR:
            resumes = self._trimmed(clips[0], title_borrow(clips[0].duration), shown=True)
            backdrop = Backdrops(self.background_renderer, canvas).behind(
                None, resumes, title_settings.title_duration
            )
        content_clip = self.background_renderer.render_first_clip(
            clips,
            title_output_dir,
            target_w,
            target_h,
            detected_fps,
            hdr_type,
            seconds=_BORROW_SECONDS,
        )

        title_screen = generator.generate_title_screen(
            year=title_settings.year,
            month=title_settings.month,
            start_date=title_settings.start_date,
            end_date=title_settings.end_date,
            person_name=title_settings.person_name,
            birthday_age=title_settings.birthday_age,
            content_clip_path=content_clip,
            content_continues=title_borrow(clips[0].duration) > 0,
            backdrop=backdrop,
            frame_progress=_frame_progress,
        )
        logger.info(f"Generated title screen: {title_screen.path}")
        return title_screen, True, content_clip

    def _picture_cards(
        self, generator: Any, canvas: tuple[int, int, int, str | None]
    ) -> PictureCards | None:
        """The cards that lie over the film's pictures, or None when they have a colour."""
        titles = self.settings.title_screens
        if titles is None or titles.fade_color != BLUR:
            return None
        return PictureCards(generator, Backdrops(self.background_renderer, canvas))

    def _with_cards_placed(
        self,
        clips: list[AssemblyClip],
        cards: PictureCards | None,
        titles: TitleScreenSettings,
        fps: float,
        is_trip: bool,
        progress: Callable[[float, str], None] | None,
    ) -> list[AssemblyClip]:
        """The film's shots drawn for as long as they show, and its cards when they lie over them."""
        if cards is None:
            return self._with_photos_moving(clips, {}, fps)
        # WHY before the title: a photo is drawn once, for as long as the title and the cards
        # around it show it, so they have to have their places first.
        sequence = TitleDividerPlanner(cards, titles).select_divider_strategy(
            clips, _in_band(progress, 0.0, _CARDS_PLANNED), is_trip
        )
        return self._with_photos_moving(sequence, cards.behind(sequence), fps)

    def assemble_with_titles(
        self,
        clips: list[AssemblyClip],
        output_path: Path,
        assemble_fn: AssembleFn,
        progress_callback: Callable[[float, str], None] | None = None,
    ) -> Path:
        """Assemble clips with title screens, dividers, and ending screen.

        Args:
            clips: List of content clips.
            output_path: Path for output video.
            assemble_fn: Callback to the assembler's assemble() method.
            progress_callback: Progress callback (0.0 to 1.0).

        Returns:
            Path to assembled video.
        """
        self._borrowed.clear()
        self._validate_certified_content(clips)
        if not clips:
            raise ValueError("No clips provided")
        # WHY a copy: the caller's list is the selected cut, which the render
        # worker checks against the plan. What the titles borrow is composition.
        clips = self._on_the_beat(clips.copy())

        title_settings = self.settings.title_screens
        if title_settings is None or not title_settings.enabled:
            return self._assemble_certified_content(
                clips, output_path, assemble_fn, progress_callback
            )

        try:
            from immich_memories.titles import TitleScreenGenerator
        except ImportError as e:
            logger.warning(f"Title screens not available: {e}")
            return self._assemble_certified_content(
                clips, output_path, assemble_fn, progress_callback
            )

        target_w, target_h, detected_fps, hdr_type = self._resolve_assembly_params(clips)
        title_config = self._build_title_config(title_settings, target_w, target_h, detected_fps)
        title_output_dir = output_path.parent / ".title_screens"
        title_output_dir.mkdir(parents=True, exist_ok=True)

        mood = title_settings.mood
        if mood is None:
            mood = aggregate_mood_from_clips(clips)
            logger.info(
                f"Auto-detected mood from clips: {mood}"
                if mood
                else "No mood detected from clips, using default style"
            )

        generator = TitleScreenGenerator(
            config=title_config, mood=mood, output_dir=title_output_dir
        )

        # Progress budget within assemble_with_titles (see the _TITLE_END constants):
        #   0.00 - 0.35  Title screen or trip map (~90s at 4K)
        #   0.35 - 0.45  Dividers or location cards, one step per card
        #   0.45 - 0.50  Ending screen (~90s at 4K)
        #   0.50 - 1.00  Streaming encode of all clips
        import time as _time

        _t_title_start = _time.monotonic()

        is_trip = getattr(title_settings, "memory_type", None) == "trip"
        canvas = (target_w, target_h, detected_fps, hdr_type)
        cards = self._picture_cards(generator, canvas)
        sequence = self._with_cards_placed(
            clips, cards, title_settings, detected_fps, is_trip, progress_callback
        )
        clips = [clip for clip in sequence if not clip.is_title_screen]

        title_screen, use_content_bg, content_clip = self._opening_title(
            clips,
            generator,
            title_settings,
            title_output_dir,
            canvas,
            progress_callback,
        )

        final_clips = [_title_clip(title_screen, clips[0], into_its_clip=use_content_bg)]

        # WHY every clip, certified or not: the title plays the first clip's
        # opening half-second in slow motion, so the clip starts after it.
        # Exempting certified clips (every editorial one) replayed that
        # half-second and the picture visibly jumped back at the cut. The
        # certificate still holds: title + clip + ending cover the interval once.
        if use_content_bg and content_clip:
            place = next(n for n, clip in enumerate(sequence) if clip is clips[0])
            self._trim_first_clip(
                clips, title_borrow(clips[0].duration), shown=title_screen.words is not None
            )
            sequence[place] = clips[0]

        _t_title_done = _time.monotonic()
        if progress_callback:
            progress_callback(_TITLE_END, coded(Stage.RENDER_TITLE_READY))

        # 2-3. Clips with dividers
        dividers = _in_band(progress_callback, _TITLE_END, _ENDING_START)
        if cards is not None:
            final_clips.extend(cards.drawn(sequence, dividers))
        else:
            planner = TitleDividerPlanner(generator, title_settings)
            final_clips.extend(planner.select_divider_strategy(clips, dividers, is_trip))
        _t_dividers_done = _time.monotonic()

        # 4. Ending screen: content-backed even for trips
        # whose INTRO is a map.
        if title_settings.show_ending_screen:
            self._generate_ending(
                clips,
                final_clips,
                generator,
                title_output_dir,
                target_w,
                target_h,
                detected_fps,
                hdr_type,
                progress_callback,
            )

        _t_ending_done = _time.monotonic()
        from immich_memories.processing.film_timeline import measure_film_timeline

        self.settings.film_timeline = measure_film_timeline(final_clips, title_settings)
        borrowed = sum(head + tail for head, tail in self._borrowed.values())
        title_note = (
            f"; {borrowed:.1f}s of selected content used in title backgrounds" if borrowed else ""
        )
        logger.info("Final timeline: %s%s", self.settings.film_timeline.describe(), title_note)

        # 5. Assemble
        if progress_callback:
            progress_callback(_ENCODE_START, coded(Stage.RENDER_ENCODING))
        logger.info(f"Assembling {len(final_clips)} clips (including title screens)")
        result = self._encode_composed_clips(
            final_clips, output_path, assemble_fn, progress_callback, (target_w, target_h)
        )
        _t_encode_done = _time.monotonic()
        # Seconds spent building each part, not seconds of film: the opening card, the
        # month dividers (and their selection), the ending card, then the encode.
        total_dur = _t_encode_done - _t_title_start
        logger.info(
            f"Assembly timing ({len(final_clips)} clips, {total_dur:.1f}s spent): "
            f"opening card {_t_title_done - _t_title_start:.1f}s, "
            f"dividers {_t_dividers_done - _t_title_done:.1f}s, "
            f"ending card {_t_ending_done - _t_dividers_done:.1f}s, "
            f"encode {_t_encode_done - _t_ending_done:.1f}s"
        )
        return result

    def _encode_composed_clips(
        self,
        final_clips: list[AssemblyClip],
        output_path: Path,
        assemble_fn: AssembleFn,
        progress_callback: Callable[[float, str], None] | None,
        resolution: tuple[int, int],
    ) -> Path:
        """Encode the composed sequence, leaving the caller's settings as they were."""
        # WHY: pre-decide transitions for the full clip list so the assembler
        # doesn't call get_transition_types (which rebuilds HDR context from
        # the extended clip list, causing HDR type index mismatches).
        transitions = self._decide_transitions_for_final_clips(final_clips)
        logger.info("Transitions: %s", describe_joins(transitions))

        saved = (
            self.settings.transition,
            self.settings.target_resolution,
            self.settings.auto_resolution,
            self.settings.predecided_transitions,
        )
        self.settings.transition = TransitionType.SMART
        self.settings.target_resolution = resolution
        self.settings.auto_resolution = False
        self.settings.predecided_transitions = transitions

        # WHY: Scale encoding progress into 0.50-1.0 range so it doesn't
        # reset the overall progress back to 0% after title generation.
        def _scaled_encode_cb(pct: float, msg: str) -> None:
            if progress_callback:
                progress_callback(_ENCODE_START + pct * (1 - _ENCODE_START), msg)

        try:
            return self._assemble_certified_content(
                final_clips, output_path, assemble_fn, _scaled_encode_cb
            )
        finally:
            (
                self.settings.transition,
                self.settings.target_resolution,
                self.settings.auto_resolution,
                self.settings.predecided_transitions,
            ) = saved
