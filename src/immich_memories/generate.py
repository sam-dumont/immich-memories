"""Standalone video generation orchestrator.

Usable from the CLI, the scheduler, or the web server.
All UI interaction is replaced by a progress callback.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from pathlib import Path
from typing import TYPE_CHECKING, Literal, overload

from immich_memories.db import Store, open_store
from immich_memories.db.leases import Lease, LeaseHeldError
from immich_memories.generate_clips import cleanup_temp_clips, cleanup_temp_dirs, keep_temp_clips
from immich_memories.generate_delivery import (
    deliver_with_operational_progress,
    safe_delivery_message,
)
from immich_memories.generate_lost_shots import (
    LostShots,
    announce_waiting,
    refuse_lost_shots,
    riding_out_outages,
)
from immich_memories.generate_music_first import FilmMusic, make_film_music
from immich_memories.generate_settings import run_music_phase
from immich_memories.operational_warnings import render_warning
from immich_memories.operations.cancellation import PipelineCancelled
from immich_memories.operations.phases import OperationalPhase, PhaseEvent
from immich_memories.operations.run_index import record_run_attempt
from immich_memories.processing.output_canvas import OutputCanvas
from immich_memories.processing.output_contract import (
    DecodeCheck,
    OutputProbe,
    carried_verification,
    publish_validated_output,
    validate_output,
    video_stream_digest,
)
from immich_memories.processing.song_cues import SongCues
from immich_memories.timeperiod import DateRange
from immich_memories.tracking.timed import timed

if TYPE_CHECKING:
    from immich_memories.analysis.runtime.plan import EditorialSelection
    from immich_memories.api.immich import SyncImmichClient
    from immich_memories.api.models import VideoClipInfo
    from immich_memories.api.outage import OutageWatch
    from immich_memories.config.loader import Config
    from immich_memories.generate_film_effects import DrawnEffects, FilmEffects
    from immich_memories.generate_film_places import FilmPlaces
    from immich_memories.processing.assembly_config import AssemblyClip
    from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer
    from immich_memories.processing.film_timeline import ShotTimes
    from immich_memories.processing.shot_layout import ShotLayout
    from immich_memories.processing.timeline_budget import TimelinePlan
    from immich_memories.tracking import RunTracker
    from immich_memories.tracking.models import RunMetadata

from immich_memories.generate_heads import FilmHeads  # noqa: E402
from immich_memories.generate_progress import (  # noqa: E402
    OperationalProgress,
    PipelineProgress,
    report_progress,
)
from immich_memories.progress_text import Stage, coded  # noqa: E402

logger = logging.getLogger(__name__)


@dataclass
class GenerationParams:
    """All parameters needed for video generation, decoupled from UI state."""

    clips: list[VideoClipInfo]
    output_path: Path
    config: Config

    # Immich connection (needed for downloads and upload)
    client: SyncImmichClient | None = None

    # Assembly settings
    transition: str = "crossfade"
    transition_duration: float = 0.5
    output_resolution: str | None = None
    output_orientation: str | None = None
    output_canvas: OutputCanvas | None = None
    output_crf: int | None = None
    # The film's frame rate, which its videos decide once, as they are prepared (#2475): its stills
    # move at it and the film plays at it. None until preparation knows it.
    photo_fps: int | None = None
    # The HDR transfer a still is rendered in: the film's, when its videos settle it
    # (#2709). None leaves a still in its own transfer.
    photo_transfer: HdrTransfer | None = None

    # Title settings
    title: str | None = None
    subtitle: str | None = None
    # Who wrote `title`: a TitleSource value; None reads as a plain override.
    title_source: str | None = None
    memory_type: str | None = None
    memory_preset_params: dict = field(default_factory=dict)
    person_name: str | None = None
    # Every person the film is about, as given; recorded on the run.
    person_names: tuple[str, ...] = ()
    date_start: date | None = None
    date_end: date | None = None
    source: str = "manual"
    memory_key_override: str | None = None
    memory_category: str | None = None
    memory_people: tuple[str, ...] = ()
    automation_attempt_id: str | None = None

    # Music
    music_path: Path | None = None
    # The film plays on the music recorded there, or None for what `audio.soundtrack` says.
    recorded_music: bool | None = None
    music_volume: float = 1.0
    no_music: bool = False
    original_audio: bool = True

    # Upload
    upload_enabled: bool = False
    upload_album: str | None = None

    # Clip overrides from review step
    clip_segments: dict[str, tuple[float, float]] = field(default_factory=dict)
    # Seconds a drawn join shows of a video before its segment and after it, where it is long.
    clip_spares: dict[str, tuple[float, float]] = field(default_factory=dict)
    clip_rotations: dict[str, int | None] = field(default_factory=dict)
    editorial_selections: tuple[EditorialSelection, ...] = ()
    # Neighbouring shots of the canvas's other shape that share one slot (#2468):
    # decided once before preparation, or carried by a render worker's plan.
    shot_layout: ShotLayout | None = None
    # The film's place texts as the app resolved them, in a render worker's plan (#3245).
    # None names them here.
    film_places: FilmPlaces | None = None
    # What the app sent a render worker of the film's effects; None reads the run's folder.
    film_effects: FilmEffects | None = field(default=None, repr=False)

    # Output format and display
    scale_mode: str | None = None
    output_format: str | None = None
    add_date_overlay: bool = False
    add_place_overlay: bool = False
    debug_preserve_intermediates: bool = False

    # Privacy mode
    privacy_mode: bool = False

    # Photo support
    include_photos: bool = False
    photo_assets: list | None = None  # Pre-fetched photo assets (IMAGE type)

    # Duration budget for unified photo+video selection
    target_duration_seconds: float | None = None
    # The maps' own time on top of that (`planning.auto_duration.map_seconds`).
    map_seconds: float = 0.0
    timeline_plan: TimelinePlan | None = None
    editorial_render_timing: dict | None = None
    # Selected sources preparation could not render, which left the film (#2679).
    departed_sources: tuple[str, ...] = ()
    # The film's music is made before it is drawn: its beats, in seconds, and the beat's
    # length. Assembly moves each join onto a beat it can reach (#2473).
    beat_times: tuple[float, ...] = ()
    beat_period: float = 0.0
    song_cues: SongCues = SongCues()  # its bar lines, for the same pass (#3136)
    editorial_duration_realization: dict | None = None
    # The attempt the cut was selected from, so the run id can find its plan and trace.
    editorial_attempt_dir: Path | None = None
    # Shared across render parameter copies so the CLI can explain a missing --include.
    asked_left_out_for_duration: set[str] = field(default_factory=set, repr=False, compare=False)
    # Explicit review changes; the original editorial plan remains unchanged.
    editorial_owner_edits: dict | None = None

    # Automation chose this film itself, so it is not kept with shots an outage took.
    chosen_by_automation: bool = False
    # The render's wait for an Immich that goes away, shared by its clients and threads.
    outage_watch: OutageWatch | None = None

    # The heads Immich has no face for, looked for once per film and shared by its redraws.
    heads: FilmHeads = field(default_factory=FilmHeads, repr=False, compare=False)

    # The photos the film goes through into its next one, and the opening in each: left, top,
    # right and bottom in shares of the photo.
    openings: Mapping[str, tuple[float, float, float, float]] = field(default_factory=dict)

    # Progress callback: (phase, progress_fraction, status_message)
    progress_callback: Callable[[str, float, str], None] | None = None

    # Stable outer lifecycle. Legacy progress_callback remains a compatibility detail.
    phase_callback: Callable[[PhaseEvent], None] | None = None
    completed_operational_phase: OperationalPhase | None = None

    # Frame preview callback: receives JPEG bytes for live UI thumbnail
    frame_preview_callback: Callable[[bytes], None] | None = None


@dataclass(frozen=True, slots=True)
class PreparedGeneration:
    """A rendered film awaiting caller-managed post-processing and its one decode check.

    ``path`` is where the film is published. Until ``publish`` runs, the film
    sits at ``staged_path``, and music is mixed into it there.
    """

    path: Path
    encoding_plan: EncodingPlan
    assembly_clips: tuple[AssemblyClip, ...]
    clips_analyzed: int
    clips_selected: int
    # The assembly engine is the only place the final sequence and its
    # transitions coexist, so a caller finishing the run later cannot work these
    # out for itself -- they have to travel with the artifact (#466, #479).
    music_mute_windows: list[tuple[float, float]] | None = None
    shot_times: ShotTimes = field(default_factory=dict)
    # Everything the film plays, in order, each with the join it leaves by (`film_parts`).
    film_parts: list[dict] = field(default_factory=list)
    duration_warning: str | None = None
    # The shots an Immich that did not come back cost the film.
    lost_shots: LostShots = field(default_factory=LostShots)
    render_metrics: dict[str, object] = field(default_factory=dict)
    # Wall time this machine spent rendering the film; None when a worker did.
    # The decode check of the same film is bounded by it.
    encode_seconds: float | None = None
    # None when the film is already at ``path``.
    staged_path: Path | None = None
    # A decode that already vouches for these bytes: the worker's, bound by digest.
    verified: OutputProbe | None = None
    # The encoder family a render worker reports it used; None for a local render or
    # a worker too old to say, where the run record keeps this machine's own probe.
    render_backend: str | None = None
    # What became of the cut's effects, for the app that asked a worker; None without a plan.
    drawn_effects: DrawnEffects | None = field(default=None, repr=False)
    # What of the cut's effects isn't in the film, as the run's record says it.
    effects_left_out: tuple[str, ...] = ()

    @property
    def current_path(self) -> Path:
        """Where the film is now, and where post-processing writes."""
        return self.staged_path or self.path

    @timed("render.playback_check")
    def publish(self, decode_check: DecodeCheck | None = None) -> OutputProbe:
        """Decode the film once, as it stands after its last write, then publish it at ``path``.

        A decode that already vouches for the same bytes is reused. A film that
        fails stays where it is, and the error names it.
        """
        if decode_check is not None and decode_check.progress is not None:
            decode_check.progress(coded(Stage.RENDER_CHECK))
        if self.staged_path is None:
            return validate_output(
                self.path, self.encoding_plan, decode_check, verified=self.verified
            )
        return publish_validated_output(
            self.staged_path,
            self.path,
            self.encoding_plan,
            decode_check=decode_check,
            verified=self.verified,
        )


def _verified_video_digest(prepared: PreparedGeneration) -> str | None:
    """The video packets an earlier decode vouched for, when there is one."""
    return video_stream_digest(prepared.current_path) if prepared.verified is not None else None


def _with_decode_kept(prepared: PreparedGeneration, video_digest: str | None) -> PreparedGeneration:
    """The film, still vouched for by its earlier decode if the music remux copied its video.

    The decode check reads only the video stream, so unchanged packets keep the decode.
    """
    if video_digest is None:
        return prepared
    verified = carried_verification(prepared.current_path, prepared.verified, video_digest)
    return replace(prepared, verified=verified)


class GenerationError(Exception):
    """Raised when video generation fails."""


class ShotsLostError(GenerationError):
    """Raised when automation's film lost shots to an Immich that did not come back."""

    def __init__(self, message: str, lost: LostShots) -> None:
        super().__init__(message)
        self.lost = lost


class DeliveryError(GenerationError):
    """Raised when a completed artifact could not be delivered to Immich."""


class PipelineLock:
    """Lease preventing concurrent pipeline runs.

    A lock file on a SQLite store, an advisory lock on PostgreSQL (so it holds across hosts).
    Non-blocking: raises GenerationError immediately if another instance holds it.
    """

    def __init__(self, lock_path: Path, store: Store | None = None) -> None:
        self._lock_path = lock_path
        self._lease = Lease("pipeline", lock_path, store)

    def __enter__(self) -> PipelineLock:
        try:
            self._lease.acquire()
        except (LeaseHeldError, OSError):
            raise GenerationError(
                f"Another instance is already running. Lock file: {self._lock_path}"
            ) from None
        return self

    def __exit__(self, *exc: object) -> None:
        self._lease.release()


def check_disk_space(
    config: Config, output_dir: Path, *, estimated_duration_seconds: float
) -> list[str]:
    """Preflight the output and cache volumes before a film is written.

    Hard-stops only for the output volume, where the film itself lands: a low
    cache volume only ever warns, since this render does not write to it. On
    the output volume, a warning below the configured threshold and an
    estimate that would not fit are two different things -- the first is
    surfaced, the second raises before any encoding starts.
    """
    from immich_memories.operations.disk_guard import (
        InsufficientDiskSpace,
        estimate_output_bytes,
        low_space_warning,
        require_room_for_film,
        volume_space,
    )

    threshold = config.output.min_free_space_gb
    warnings: list[str] = []

    output_volume = volume_space("output", output_dir)
    if output_volume is not None:
        estimated_bytes = estimate_output_bytes(
            estimated_duration_seconds, config.output.effective_crf
        )
        try:
            require_room_for_film(output_volume, estimated_bytes=estimated_bytes)
        except InsufficientDiskSpace as exc:
            raise GenerationError(str(exc)) from None
        warning = low_space_warning(output_volume, min_free_gb=threshold)
        if warning:
            warnings.append(warning)

    cache_volume = volume_space("cache", config.cache.cache_path)
    if cache_volume is not None:
        warning = low_space_warning(cache_volume, min_free_gb=threshold)
        if warning:
            warnings.append(warning)

    for warning in warnings:
        logger.warning("%s", render_warning(warning))
    return warnings


@overload
def generate_memory(
    params: GenerationParams,
    *,
    run_tracker: RunTracker | None = None,
    defer_finalization: Literal[False] = False,
) -> Path: ...


@overload
def generate_memory(
    params: GenerationParams,
    *,
    run_tracker: RunTracker,
    defer_finalization: Literal[True],
) -> PreparedGeneration: ...


def generate_memory(
    params: GenerationParams,
    *,
    run_tracker: RunTracker | None = None,
    defer_finalization: bool = False,
) -> Path | PreparedGeneration:
    """Run the full video generation pipeline synchronously.

    Acquires a file lock to prevent concurrent runs, then executes
    the full pipeline: extract → assemble → music → one decode check and
    publish → upload. With ``defer_finalization`` it returns after assembly,
    and the caller owns the music and ``PreparedGeneration.publish``.
    """
    if not params.clips:
        raise GenerationError("No clips provided for generation")
    if defer_finalization and run_tracker is None:
        raise ValueError("Deferred finalization requires a caller-owned RunTracker")

    from immich_memories.free_text.trace import save_picks
    from immich_memories.processing.ffmpeg_threads import limit_opencv_threads
    from immich_memories.tracking.report_context import record_assets
    from immich_memories.tracking.run_observations import observe_render

    limit_opencv_threads()
    # Single-instance lock: prevent concurrent pipeline runs from corrupting state
    lock_path = params.config.cache.database_path.parent / ".lock"
    with (
        PipelineLock(lock_path, open_store(params.config)),
        observe_render(params.config),
        riding_out_outages(params),
    ):
        record_assets(params.clips)
        save_picks(clip.asset.id for clip in params.clips)
        if run_tracker is None and not defer_finalization:
            return _generate_memory_inner(params)
        return _generate_memory_inner(
            params,
            run_tracker=run_tracker,
            defer_finalization=defer_finalization,
        )


def build_memory_key(params: GenerationParams) -> str | None:
    """Compute deterministic dedup key from generation params, or None if incomplete."""
    if params.memory_key_override is not None:
        return params.memory_key_override
    if not (params.memory_type and params.date_start and params.date_end):
        return None
    from immich_memories.automation.candidates import make_memory_key

    # Every person a film is about names it: a pair keyed for its first person alone would
    # stand in for that person's own film and leave the pair's to be proposed again (#2367).
    if len(params.memory_people) > 1:
        person_names = list(params.memory_people)
    else:
        person_names = [params.person_name] if params.person_name else []
    # An album is one memory whatever its pictures turn out to be: a trip read from one keeps
    # the album's key, the one its earlier films were filed under.
    kind = "album" if params.memory_preset_params.get("album_id") else params.memory_type
    return make_memory_key(kind, params.date_start, params.date_end, person_names)


def _complete_music_phase(
    params: GenerationParams,
    assembly_clips: list,
    result_path: Path,
    run_output_dir: Path,
    run_tracker: RunTracker,
    encoding_plan: EncodingPlan,
    operational: OperationalProgress,
    progress: PipelineProgress,
    mute_windows: list[tuple[float, float]] | None = None,
    music: FilmMusic | None = None,
    film_parts: list[dict] | None = None,
):
    """Run or explicitly skip music while emitting the shared outer phase.

    ``music`` is the track made before the film was drawn, which is mixed as it is.
    """
    from immich_memories.audio.mixer import music_lift_windows
    from immich_memories.generate_music import level_film_sound

    if not params.original_audio:
        from immich_memories.generate_music import mute_original_audio

        progress.report("music", 0.0, coded(Stage.RENDER_MUSIC_MUTE))
        mute_original_audio(result_path, encoding_plan)
        # Source music is gone too: it must not silence the requested soundtrack.
        mute_windows = None

    if params.no_music:
        from immich_memories.generate_music import MusicPhaseResult

        level_film_sound(result_path, encoding_plan)
        operational.emit(OperationalPhase.MUSIC, 0, 0, "Music disabled")
        return MusicPhaseResult(applied=False)

    operational.emit(OperationalPhase.MUSIC, 0, 1, "Generating music")
    progress.report("music", 0.0, coded(Stage.RENDER_MUSIC))
    result = run_music_phase(
        params,
        assembly_clips,
        result_path,
        run_output_dir,
        run_tracker,
        encoding_plan=encoding_plan,
        mute_windows=mute_windows,
        lift_windows=music_lift_windows(params, film_parts or (), run_tracker.db.store),
        music=music,
    )
    if not result.applied:
        level_film_sound(result_path, encoding_plan)
    progress.report(
        "music",
        1.0,
        coded(Stage.RENDER_MUSIC_WARNING if result.warning else Stage.RENDER_MUSIC_READY),
    )
    operational.emit(
        OperationalPhase.MUSIC,
        1,
        1,
        render_warning(result.warning) if result.warning else "Music ready",
    )
    return result


def _music_first(
    params: GenerationParams,
    run_output_dir: Path,
    run_tracker: RunTracker,
    progress: PipelineProgress,
    phase_times: dict[str, float],
    *,
    deferred: bool,
) -> tuple[GenerationParams, FilmMusic | None]:
    """Make the film's music before drawing it, and hand its beats to the render.

    No music (None) leaves it to after the render. Its progress is its own step,
    ``music_first``: the public phases and the bar only move forward, and the music
    phase after the render mixes it in. A deferred run (the worker) leaves its music to
    the app that asked for the film.
    """
    if deferred or params.no_music:
        return params, None
    from immich_memories.tracking import timing

    def report(_phase: str, fraction: float, message: str) -> None:
        progress.report("music_first", fraction, message)

    report("music", 0.0, coded(Stage.RENDER_MUSIC))
    run_tracker.start_phase("music", 1)
    with timing.span("render.music_first") as span:
        try:
            music = make_film_music(params, run_output_dir, report)
        except Exception:  # WHY: optional music never costs the film; it is tried again after
            logger.warning("Music could not be made before the render; it is made after it")
            logger.debug("Music first failed", exc_info=True)
            music = None
    phase_times["music"] = span.duration
    run_tracker.complete_phase(items_processed=1 if music is not None else 0)
    if music is not None and music.beats:
        params = replace(
            params, beat_times=music.beats, beat_period=music.period, song_cues=music.cues
        )
    return params, music


def _fail_run_if_running(run_tracker: RunTracker, message: str) -> None:
    """Fail only the still-running authoritative row, never a committed artifact."""
    try:
        persisted = run_tracker.db.get_run(run_tracker.run_id)
    except Exception:  # WHY: an unknown lifecycle must not be destructively rewritten
        logger.error("Could not inspect run lifecycle after generation failure")
        return
    if persisted is None or persisted.status != "running":
        return
    try:
        run_tracker.fail_run(message)
    except Exception:  # WHY: preserve the primary safe generation failure
        logger.error("Could not persist generation failure state")


def _keep_run_warnings(run_tracker: RunTracker, warnings: list[str]) -> None:
    """Put the reason on the failed run's own record, where its page and automation read it."""
    try:
        run_tracker.db.update_run_status(run_tracker.run_id, "running", warnings=warnings)
    except Exception:  # WHY: the failure itself must reach the caller whatever the store says
        logger.error("Could not persist why the run failed")


def _cancel_run_on_stop(stop: BaseException, run_tracker: RunTracker) -> None:
    """A stop from the user ends the row as cancelled, never a committed artifact."""
    if isinstance(stop, DeliveryError):
        return
    try:
        persisted = run_tracker.db.get_run(run_tracker.run_id)
        if persisted is not None and persisted.status == "running":
            run_tracker.cancel_run()
    except Exception:  # WHY: the stop itself must reach the caller whatever the store says
        logger.error("Could not persist cancellation state")


def _artifact_warnings(
    params: GenerationParams,
    duration_warning: str | None,
    music_warning: str | None,
    disk_warnings: list[str] | None = None,
) -> list[str]:
    from immich_memories.analysis.runtime.duration_advisory import editorial_duration_warning

    warnings = [
        warning
        for warning in (
            editorial_duration_warning(params.editorial_duration_realization),
            duration_warning,
            music_warning,
        )
        if warning
    ]
    warnings.extend(disk_warnings or [])
    return warnings


def _clear_run_intermediates(
    params: GenerationParams,
    assembly_clips: list,
    run_output_dir: Path,
) -> None:
    """Cleanup never masks the outcome of the run it is closing."""
    try:
        if params.debug_preserve_intermediates:
            keep_temp_clips(assembly_clips, run_output_dir / ".intermediates")
        else:
            cleanup_temp_clips(assembly_clips)
    except OSError:
        logger.debug("Temp clip cleanup failed", exc_info=True)
    try:
        if not params.debug_preserve_intermediates:
            cleanup_temp_dirs(run_output_dir)
    except OSError:
        logger.debug("Temp dir cleanup failed", exc_info=True)
    # rmdir only succeeds on an empty folder: a stopped render leaves nothing worth keeping.
    with contextlib.suppress(OSError):
        run_output_dir.rmdir()


def _record_run(
    params: GenerationParams,
    run_tracker: RunTracker,
    observed_run: RunMetadata | None,
    estimated_duration_seconds: int,
) -> None:
    """Start the run's record, or describe the one its command already opened."""
    date_range = _requested_date_range(params)
    if observed_run is None:
        run_tracker.start_run(
            person_name=params.person_name,
            person_names=params.person_names,
            date_range=date_range,
            target_duration_seconds=estimated_duration_seconds,
            memory_type=params.memory_type,
            memory_key=build_memory_key(params),
            memory_category=params.memory_category,
            memory_people=params.memory_people,
            source=params.source,
            automation_attempt_id=params.automation_attempt_id,
        )
        return
    run_tracker.db.describe_run(
        replace(
            observed_run,
            person_name=params.person_name,
            person_names=params.person_names,
            date_range_start=(
                date_range.start.date() if date_range else observed_run.date_range_start
            ),
            date_range_end=(date_range.end.date() if date_range else observed_run.date_range_end),
            target_duration_seconds=estimated_duration_seconds,
            memory_type=params.memory_type,
            memory_key=build_memory_key(params),
            memory_category=params.memory_category,
            memory_people=params.memory_people,
            source=params.source,
            automation_attempt_id=params.automation_attempt_id,
        )
    )


def _follow_redrawn_id(run_id: str, run_output_dir: Path, slug: str) -> tuple[str, Path]:
    """Name the run folder after the id `start_run` redrew on a same-second collision."""
    from immich_memories.logging_config import set_current_run_id

    set_current_run_id(run_id)
    renamed = run_output_dir.with_name(f"{slug}_{run_id}")
    run_output_dir.rename(renamed)
    return run_id, renamed


def _requested_date_range(params: GenerationParams) -> DateRange | None:
    """Persist resolved scope before rendering so failed runs can render their saved cut."""
    if params.date_start is None or params.date_end is None:
        return None
    return DateRange(
        datetime.combine(params.date_start, time.min),
        datetime.combine(params.date_end, time.max),
    )


def _generate_memory_inner(
    params: GenerationParams,
    *,
    run_tracker: RunTracker | None = None,
    defer_finalization: bool = False,
) -> Path | PreparedGeneration:
    """Inner pipeline — runs under PipelineLock."""
    from immich_memories.processing.editorial_timing import prepare_certified_timeline

    prepare_certified_timeline(params)
    from immich_memories.security import sanitize_filename
    from immich_memories.tracking import RunTracker
    from immich_memories.tracking.run_observations import current_tracker

    observed = current_tracker()
    run_tracker = run_tracker or observed
    observed_run = (
        observed.current_run if observed is not None and run_tracker is observed else None
    )
    if run_tracker is None:
        # Its id is drawn here, so a same-second start that holds it gets a new one, not a failure.
        run_tracker = RunTracker(store=open_store(params.config))
    run_id = run_tracker.run_id

    # Tag all log lines with run_id for correlation
    from immich_memories.logging_config import set_current_run_id

    set_current_run_id(run_id)

    # Create output directory structure
    dir_slug = params.output_path.stem
    run_output_dir = params.output_path.parent / f"{dir_slug}_{run_id}"
    run_output_dir.mkdir(parents=True, exist_ok=True)

    estimated_duration_seconds = round(
        params.target_duration_seconds or _total_clip_duration(params)
    )

    # Preflight: name the volume, the free space and the estimate before writing a film.
    disk_warnings = check_disk_space(
        params.config, run_output_dir, estimated_duration_seconds=estimated_duration_seconds
    )
    requested_output_path = run_output_dir / sanitize_filename(params.output_path.name)

    _record_run(params, run_tracker, observed_run, estimated_duration_seconds)
    if run_tracker.run_id != run_id:
        run_id, run_output_dir = _follow_redrawn_id(run_tracker.run_id, run_output_dir, dir_slug)
        requested_output_path = run_output_dir / requested_output_path.name
    operational = OperationalProgress(params, run_tracker)
    operational.emit_unperformed_prerequisites(OperationalPhase.DISCOVERY)

    assembly_clips: list = []  # WHY: populated in try, needed in finally for cleanup
    pending_error: GenerationError | None = None
    music: FilmMusic | None = None

    try:
        from immich_memories.tracking import timing

        _phase_times: dict[str, float] = {}
        _phase_start = timing.clock()
        pp = PipelineProgress(params, len(params.clips))
        announce_waiting(params, operational, pp.shown_fraction)
        params = replace(params, progress_callback=pp.report)

        from immich_memories.analysis.llm.async_bridge import run_sync
        from immich_memories.generate_render import render_base
        from immich_memories.local_inference import local_models

        # Selection has closed its scorers. Reap the warm reader and idle native buffers
        # before source preparation and titles compete for the same device memory.
        run_sync(local_models.release(unused_buffers=True))
        # The music comes first, so the film's cuts can land on its beat (#2473).
        params, music = _music_first(
            params, run_output_dir, run_tracker, pp, _phase_times, deferred=defer_finalization
        )
        prepared = render_base(
            params,
            requested_output_path,
            run_output_dir,
            run_tracker,
            operational,
            pp,
            _phase_times,
        )
        assembly_clips = list(prepared.assembly_clips)
        refuse_lost_shots(params, prepared.lost_shots)
        result_path = prepared.path
        plan = prepared.encoding_plan
        duration_warning = prepared.duration_warning
        if defer_finalization:
            return prepared

        decode_check = DecodeCheck(
            encode_seconds=prepared.encode_seconds,
            progress=lambda message: pp.report("check", 1.0, message),
        )

        # Phase 3: Music, mixed into the film before it is published
        # A worker's decode of the film stands across a remux that copies its video (#2709).
        worker_video = _verified_video_digest(prepared)
        with timing.span("render.music") as music_span:
            music_result = _complete_music_phase(
                params,
                assembly_clips,
                prepared.current_path,
                run_output_dir,
                run_tracker,
                plan,
                operational,
                pp,
                mute_windows=prepared.music_mute_windows,
                film_parts=prepared.film_parts,
                music=music and replace(music, shot_times=prepared.shot_times),
            )
        _phase_times["music"] = _phase_times.get("music", 0.0) + music_span.duration
        prepared = _with_decode_kept(prepared, worker_video)

        final_probe = prepared.publish(decode_check)
        artifact_warnings = [
            *prepared.lost_shots.warnings(),
            *prepared.effects_left_out,
            *_artifact_warnings(params, duration_warning, music_result.warning, disk_warnings),
        ]
        run_tracker.complete_artifact(
            result_path,
            final_probe,
            artifact_warnings,
            delivery_requested=params.upload_enabled,
            delivery_album=params.upload_album,
            clips_analyzed=len(params.clips),
            clips_selected=prepared.clips_selected,
        )
        record_run_attempt(
            run_id, params.editorial_attempt_dir, result_path, store=run_tracker.db.store
        )

        # Phase 4: Upload (if requested)
        deliver_with_operational_progress(
            params,
            result_path,
            run_tracker,
            operational,
            recheck=lambda: validate_output(result_path, plan, decode_check, verified=final_probe),
        )

        _phase_times["total"] = timing.clock() - _phase_start
        if collected := timing.active():
            collected.interval("generation", _phase_start, _phase_times["total"], len(params.clips))
        _log_phase_timing(_phase_times, len(assembly_clips))

        report_progress(params, "done", 1.0, coded(Stage.RENDER_COMPLETE))
        operational.emit(OperationalPhase.COMPLETE, 1, 1, "Complete")

        return result_path

    except (DeliveryError, KeyboardInterrupt, PipelineCancelled) as stop:
        _cancel_run_on_stop(stop, run_tracker)
        raise
    except ShotsLostError as e:
        message = render_warning(str(e))
        _keep_run_warnings(run_tracker, e.lost.warnings())
        _fail_run_if_running(run_tracker, message)
        pending_error = ShotsLostError(message, e.lost)
    except GenerationError as e:
        safe_msg = safe_delivery_message(e, params.config)
        _fail_run_if_running(run_tracker, safe_msg)
        pending_error = GenerationError(safe_msg)
    except (
        Exception
    ) as e:  # WHY: top-level generation boundary — converts unknown errors to GenerationError
        safe_msg = safe_delivery_message(e, params.config)
        logger.error("Video generation failed: %s", safe_msg)
        _fail_run_if_running(run_tracker, safe_msg)
        pending_error = GenerationError(f"Generation failed: {safe_msg}")
    finally:
        _clear_run_intermediates(params, assembly_clips, run_output_dir)
        set_current_run_id(None)

    assert pending_error is not None  # one of the non-delivery exception branches set it
    raise pending_error from None


def _log_phase_timing(times: dict[str, float], clip_count: int) -> None:
    """Log phase durations to help tune progress bar estimates."""
    total = times.get("total", 0)
    parts = []
    for phase in ("prepare", "assembly", "music"):
        dur = times.get(phase, 0)
        pct = (dur / total * 100) if total > 0 else 0
        parts.append(f"{phase}={dur:.1f}s ({pct:.0f}%)")
    logger.info(f"Pipeline timing ({clip_count} clips, {total:.1f}s total): {', '.join(parts)}")


def _total_clip_duration(params: GenerationParams) -> int:
    total: float = 0.0
    for clip in params.clips:
        seg = params.clip_segments.get(clip.asset.id)
        if seg:
            total += seg[1] - seg[0]
        else:
            total += clip.duration_seconds or 5.0
    return int(total)
