"""Assembly settings, title settings, assembler creation, music, and upload for generate pipeline."""

from __future__ import annotations

import logging
import math
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from immich_memories.config.models.render import normalize_scale_mode, video_fill
from immich_memories.delivery_timestamp import film_date
from immich_memories.generate_music import MusicSource
from immich_memories.generate_privacy import (
    extract_trip_pins,
    generate_trip_title_text,
    home_of_preset,
)
from immich_memories.i18n import resolve_film_locale
from immich_memories.operational_warnings import render_warning
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    TransitionType,
)
from immich_memories.processing.assembly_config import (
    transition_type as to_transition_type,
)
from immich_memories.processing.encoding_plan import (
    EncodingPlan,
    EncodingRequest,
    HdrMode,
    HdrTransfer,
    resolve_encoding_plan,
    resolve_output_selection,
)
from immich_memories.processing.hardware import (
    HWAccelCapabilities,
    detect_hardware_acceleration,
)
from immich_memories.processing.hdr_utilities import (
    check_zscale_available,
    detect_dominant_hdr_transfer,
    detect_hdr_type,
    dominant_transfer,
    hdr_transfer_votes,
    how_to_get_zscale,
    quality_encoder_preset,
)
from immich_memories.processing.map_move_timing import MapMoveTiming, StillMapTiming
from immich_memories.progress_text import Stage, coded
from immich_memories.titles.title_routing import PEOPLE_MEMORY_TYPES
from immich_memories.titles.title_source import TitleSource
from immich_memories.tracking.timed import timed

if TYPE_CHECKING:
    from immich_memories.api.film_label import FilmLabel
    from immich_memories.api.immich import SyncImmichClient
    from immich_memories.config.loader import Config
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_music import MusicPhaseResult
    from immich_memories.generate_music_first import FilmMusic
    from immich_memories.processing.encoding_plan import EncodingPlan
    from immich_memories.processing.probe_cache import ProbeCache
    from immich_memories.tracking import RunTracker
    from immich_memories.tracks.trip_way import TripWay

logger = logging.getLogger(__name__)

# In the cache folder: the heights and the land cover under the maps.
_GROUND_FOLDER = "map-ground"


def film_date_of(params: GenerationParams) -> datetime:
    """The instant this film is filed under in Immich, by `upload.film_date` (`film_date`)."""
    return film_date(
        mode=params.config.upload.film_date,
        memory_type=params.memory_type,
        date_start=params.date_start,
        date_end=params.date_end,
        assets=(clip.asset for clip in params.clips),
    )


def build_assembly_settings(
    params: GenerationParams,
    assembly_clips: list[AssemblyClip],
    *,
    probe_cache: ProbeCache | None = None,
) -> AssemblySettings:
    """Build AssemblySettings from GenerationParams."""
    from immich_memories.generate_timeline import validate_certified_content

    certified_ids = validate_certified_content(params, assembly_clips)
    certified_intervals = {
        clip.asset.id: tuple(clip.editorial_live_manifest["selected_interval"])
        for clip in params.clips
        if clip.asset.id in certified_ids and clip.editorial_live_manifest is not None
    }
    if params.editorial_render_timing is not None:
        for clip in assembly_clips:
            start = clip.input_seek
            certified_intervals.setdefault(clip.asset_id, (start, start + clip.duration))
    config = params.config

    try:
        transition_type = to_transition_type(params.transition.lower())
    except ValueError:
        transition_type = TransitionType.CROSSFADE

    from immich_memories.generate_canvas import resolve_generation_canvas

    canvas = resolve_generation_canvas(params)
    # WHY: photos and titles are rendered before final assembly. Leaving
    # assembly resolution on auto would let it make a second, conflicting
    # canvas decision after those intermediates already exist.
    auto_resolution = False
    target_resolution = (canvas.width, canvas.height)

    title_screen_settings = build_title_settings(params, config, assembly_clips)
    if title_screen_settings is not None:
        title_screen_settings.trip_way = recorded_way(params, title_screen_settings)
        if title_screen_settings.map_tiles:
            from immich_memories.processing.trip_opening import trip_opening
            from immich_memories.route_map.facts import ground_folder

            title_screen_settings.trip_opening = trip_opening(assembly_clips, title_screen_settings)
            title_screen_settings.map_ground = ground_folder(config)

    # Scale mode: CLI/param > config > default. The assembly fills videos and titles,
    # which have no crop; photos take the look itself (generate_photos).
    effective_scale_mode = video_fill(
        normalize_scale_mode(params.scale_mode or config.defaults.scale_mode)
    )

    capabilities = _film_capabilities(config)
    hdr_mode = _film_hdr_mode(config, capabilities)
    if hdr_mode is not config.output.hdr_mode:
        logger.info("NAS automatic output uses hardware H.264 with HDR-to-SDR tone mapping")
    encoding_plan = film_encoding_plan(
        params,
        detect_dominant_hdr_transfer(assembly_clips, probe_cache=probe_cache),
    )
    if encoding_plan.tone_map_to_sdr and hdr_mode is HdrMode.AUTO:
        _warn_about_tone_mapped_sources(assembly_clips, encoding_plan, probe_cache)

    return AssemblySettings(
        requested_duration=params.target_duration_seconds,
        certified_live_ids=frozenset(certified_ids),
        encoding_plan=encoding_plan,
        decode_capabilities=(
            capabilities
            if config.hardware.enabled and config.hardware.gpu_decode and capabilities.has_decoding
            else None
        ),
        encode_capabilities=capabilities,
        beat_times=params.beat_times,
        beat_period=params.beat_period,
        song_cues=params.song_cues,
        captured_at=film_date_of(params),
        transition=transition_type,
        transition_duration=params.transition_duration,
        auto_resolution=auto_resolution,
        target_resolution=target_resolution,
        frame_rate=params.photo_fps,
        title_screens=title_screen_settings,
        scale_mode=effective_scale_mode,
        add_date_overlay=params.add_date_overlay,
        add_place_overlay=params.add_place_overlay,
        caption_locale=resolve_film_locale(config.title_screens.locale),
        debug_preserve_intermediates=params.debug_preserve_intermediates,
        privacy_mode=params.privacy_mode,
        certified_content_intervals=certified_intervals,
        sound_origins=_sound_origins(params, assembly_clips),
    )


def _sound_origins(params: GenerationParams, clips: list[AssemblyClip]) -> dict[str, float]:
    from immich_memories.api.models import AssetType
    from immich_memories.generate_clips import segment_window

    if not params.config.effects.enabled:
        return {}
    starts = {
        clip.asset.id: segment_window(params, clip)[0]
        for clip in params.clips
        if clip.asset.type == AssetType.VIDEO and clip.editorial_live_manifest is None
    }
    return {
        clip.asset_id: starts[clip.asset_id] - clip.input_seek
        for clip in clips
        if not clip.is_photo and clip.asset_id in starts
    }


def _film_capabilities(config: Config) -> HWAccelCapabilities:
    return (
        detect_hardware_acceleration(config.hardware.backend)
        if config.hardware.enabled
        else HWAccelCapabilities()
    )


def _film_hdr_mode(config: Config, capabilities: HWAccelCapabilities) -> HdrMode:
    """The configured HDR mode, unless NAS hardware that only encodes H.264 makes it SDR."""
    if (
        config.tier == "basic"
        and config.output.hdr_mode is HdrMode.AUTO
        and config.output.codec_policy == "prefer_hardware"
        and capabilities.supports_h264_encode
        and not capabilities.supports_h265_encode
    ):
        return HdrMode.SDR
    return config.output.hdr_mode


def film_encoding_plan(params: GenerationParams, input_transfer: HdrTransfer) -> EncodingPlan:
    """The film's encoding contract, for sources whose dominant transfer is ``input_transfer``."""
    config = params.config
    # A CLI format override selects both a compatible codec and container.
    # With no override, the explicit output config remains authoritative.
    output_selection = resolve_output_selection(
        config_codec=config.output.codec,
        config_container=config.output.format,
        format_override=params.output_format,
    )
    capabilities = _film_capabilities(config)
    output_crf = params.output_crf if params.output_crf is not None else config.output.effective_crf
    return resolve_encoding_plan(
        EncodingRequest(
            codec=output_selection.codec,
            hdr_mode=_film_hdr_mode(config, capabilities),
            hardware_enabled=config.hardware.enabled,
            preset=quality_encoder_preset(config.output.quality, config.hardware.encoder_preset),
            crf=output_crf,
            container=output_selection.container,
            codec_policy=config.output.codec_policy,
        ),
        capabilities,
        input_transfer=input_transfer,
    )


def still_render_transfer(
    params: GenerationParams,
    prepared_videos: list[AssemblyClip],
    stills: int,
    *,
    probe_cache: ProbeCache | None = None,
) -> HdrTransfer | None:
    """The HDR transfer stills are rendered in: the film's, once its videos settle it (#2709).

    A gain-mapped still votes PQ in the film's transfer and an SDR still does not
    vote, and which a still is only shows once it is decoded. So the film's
    transfer is known before the stills only when every still being gain-mapped
    and none being so give the same answer. None leaves each still in its own
    transfer, for the assembly to convert on every frame as before.
    """
    try:
        hlg, pq = hdr_transfer_votes(prepared_videos, probe_cache=probe_cache)
    except (OSError, ValueError):
        # A prepared clip that cannot be read leaves the stills to the assembly.
        return None
    without = film_encoding_plan(params, dominant_transfer(hlg, pq)).target_transfer
    with_all = film_encoding_plan(params, dominant_transfer(hlg, pq + stills)).target_transfer
    if without is not with_all or without is HdrTransfer.NONE:
        return None
    return without


def warn_of_hdr_without_zscale(videos: list[AssemblyClip], probe_cache: ProbeCache) -> None:
    """Say before anything is drawn that this film will stop, and what to install."""
    if check_zscale_available():
        return
    hdr = sum(detect_hdr_type(video.path, probe_cache=probe_cache) is not None for video in videos)
    if hdr:
        logger.warning(
            "This film has %d HDR %s, and FFmpeg can't convert HDR without the zscale filter: "
            "it will stop when it is put together. %s",
            hdr,
            "video" if hdr == 1 else "videos",
            how_to_get_zscale(),
        )


def _warn_about_tone_mapped_sources(
    assembly_clips: list[AssemblyClip], plan: EncodingPlan, probe_cache: ProbeCache | None
) -> None:
    """Warn only for HDR sources in the library, not for the PQ stills the app renders."""
    from immich_memories.processing.hdr_utilities import hdr_source_names

    names = hdr_source_names(assembly_clips, probe_cache=probe_cache)
    if not names:
        return
    shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    logger.warning(
        "HDR input was detected (%s), but %s output cannot preserve HDR; "
        "tone-mapping the final video to SDR. Set output.codec: h265 with "
        "output.hdr_mode: auto to preserve HDR.",
        shown,
        plan.codec.value,
    )


def recorded_way(params: GenerationParams, titles: TitleScreenSettings) -> TripWay | None:
    """What was recorded of a trip, for the maps it has anyway; None when they show none."""
    from immich_memories.processing.render_worker_abilities import draws_effects

    # A film in privacy mode has invented places, which the real way would give away.
    if params.privacy_mode or not draws_effects(params.config):
        return None
    if titles.memory_type != "trip" or not titles.map_tiles:
        return None
    if not titles.animated_background:
        # Its maps are still views, where nothing travels.
        return None
    from immich_memories.generate_film_effects import routes_of
    from immich_memories.tracks.trip_way import trip_way

    try:
        return trip_way(routes_of(params))
    # WHY: a track is an extra. The kind of error alone: its message could hold a place.
    except Exception as error:  # noqa: BLE001
        logger.warning("The trip's maps show no recorded way: %s", type(error).__name__)
        return None


def build_title_settings(
    params: GenerationParams,
    config: Config,
    assembly_clips: list[AssemblyClip],
) -> TitleScreenSettings | None:
    """Build TitleScreenSettings if title screens are enabled in config."""
    if not config.title_screens.enabled:
        return None

    from immich_memories.filename_builder import build_title_person_name, get_divider_mode
    from immich_memories.titles.film_title import film_hemisphere

    # Resolved once: every title-text consumer below (trip title, settings.locale,
    # the holiday label) must never see the raw "auto" the config allows.
    resolved_locale = resolve_film_locale(config.title_screens.locale)

    title_person_name = build_title_person_name(
        memory_type=params.memory_type,
        preset_params=params.memory_preset_params,
        person_name=params.person_name,
        use_first_name_only=config.title_screens.use_first_name_only,
        locale=resolved_locale,
    )

    divider_mode = get_divider_mode(
        memory_type=params.memory_type,
        date_start=params.date_start,
        date_end=params.date_end,
    )
    if not config.title_screens.show_month_dividers:
        divider_mode = "none"

    # Trip-specific title settings
    trip_locations = None
    trip_location_names: list[str] = []
    trip_title_text = None
    if params.memory_type == "trip":
        trip_locations, trip_location_names = _trip_stops(
            params, config, assembly_clips, resolved_locale
        )
        trip_title_text = generate_trip_title_text(params.memory_preset_params, resolved_locale)

    settings = TitleScreenSettings(
        enabled=True,
        person_name=title_person_name,
        start_date=params.date_start,
        end_date=params.date_end,
        locale=resolved_locale,
        style_mode=config.title_screens.style_mode,
        style_seed=film_identity(params),
        fade_color=config.title_screens.plain_fade_color,
        title_duration=config.title_screens.title_duration,
        month_divider_duration=config.title_screens.month_divider_duration,
        ending_duration=config.title_screens.ending_duration,
        map_move=MapMoveTiming(
            min_seconds=config.title_screens.map_move_min_seconds,
            max_seconds=config.title_screens.map_move_max_seconds,
        ),
        show_month_dividers=divider_mode == "month",
        divider_mode=divider_mode,
        month_divider_threshold=config.title_screens.month_divider_threshold,
        use_first_name_only=config.title_screens.use_first_name_only,
        animated_background=config.title_screens.animated_background,
        memory_type=params.memory_type,
        hemisphere=film_hemisphere(config, params.memory_type, params.memory_preset_params),
        trip_locations=trip_locations,
        trip_location_names=trip_location_names,
        trip_title_text=trip_title_text,
        map_ground=config.cache.cache_path / _GROUND_FOLDER if config.network.map_tiles else None,
        trip_still=_still_timing(params, trip_locations or [], trip_location_names, assembly_clips),
        home_lat=params.memory_preset_params.get("home_lat"),
        home_lon=params.memory_preset_params.get("home_lon"),
        home_radius_km=params.memory_preset_params.get("home_radius_km"),
        map_tiles=config.network.map_tiles,
        title_source=TitleSource.PLACE if trip_title_text else TitleSource.FALLBACK,
    )

    if params.timeline_plan is not None:
        plan = params.timeline_plan
        settings.title_duration = plan.title_duration
        settings.month_divider_duration = plan.divider_duration
        settings.ending_duration = plan.ending_duration
        settings.max_dividers = plan.max_dividers
        settings.included_month_dividers = (
            frozenset(plan.divider_month_keys) if plan.divider_month_keys is not None else None
        )
        settings.show_ending_screen = plan.ending_duration > 0.0

    from immich_memories.titles.film_title import (
        birthday_title,
        dateless_people_title,
        holiday_title,
        special_day_title,
    )

    if day := special_day_title(
        config, params.memory_preset_params, params.memory_type, params.date_start
    ):
        # A cut made before the app titled these days kept no title of its own.
        settings.title_override, settings.title_source = day

    if occasion := holiday_title(
        params.memory_preset_params,
        params.memory_type,
        params.date_end,
        resolved_locale,
        _years_shown(params, assembly_clips),
    ):
        settings.title_override, settings.subtitle_override = occasion
        settings.title_source = TitleSource.OCCASION

    if birthday := birthday_title(
        params.memory_preset_params,
        params.memory_type,
        params.date_end,
        title_person_name,
        resolved_locale,
        _years_shown(params, assembly_clips),
    ):
        settings.title_override, settings.subtitle_override = birthday

    if people := dateless_people_title(
        params.memory_preset_params,
        params.memory_type,
        title_person_name,
        _years_shown(params, assembly_clips),
    ):
        settings.title_override, settings.subtitle_override = people

    # Apply LLM-generated title overrides
    if params.title:
        settings.title_override = params.title
        settings.subtitle_override = params.subtitle
        settings.title_source = params.title_source or TitleSource.OVERRIDE
        if settings.trip_title_text:
            # The trip map intro reads trip_title_text, not title_override, so
            # a curated title was being computed and then ignored on the one
            # screen every viewer sees. Only replaces an existing template —
            # whether a map appears at all is a separate decision.
            settings.trip_title_text = params.title

    return apply_map_tile_policy(settings)


def film_identity(params: GenerationParams) -> str:
    """What stays the same between a film and its re-renders, on this machine or a worker: the
    memory's key, which a run keeps, or the pictures of a film without one."""
    from immich_memories.generate import build_memory_key

    return build_memory_key(params) or ",".join(clip.asset.id for clip in params.clips)


def _years_shown(params: GenerationParams, assembly_clips: list[AssemblyClip]) -> set[int]:
    """The years a film across the years shows: its clips' own dates, else its pictures'.

    A holiday film, a birthdays film and a people film nobody dated are titled by the span
    of these years.
    """
    preset = params.memory_preset_params
    across_years = (
        params.memory_type == "holiday"
        or preset.get("birthday_years_back")
        or (params.memory_type in PEOPLE_MEMORY_TYPES and preset.get("window_origin"))
    )
    if not across_years:
        return set()
    dated = {
        int(clip.date[:4]) for clip in assembly_clips if clip.date and not clip.is_title_screen
    }
    return dated or {clip.asset.local_taken_at.year for clip in params.clips}


def _trip_stops(
    params: GenerationParams, config: Config, assembly_clips: list[AssemblyClip], locale: str
) -> tuple[list[tuple[float, float]], list[str]]:
    """The intro's pins: close stops grouped under one name, unnamed ones left off.

    Grouping asks the geocoder only when `network.geocoding` allows it and never in
    privacy mode, whose relocated pins would put a real place's name on a fake trip.
    """
    from immich_memories.titles.trip_stops import group_trip_stops

    if params.film_places is not None and params.film_places.trip_stops is not None:
        given = params.film_places.trip_stops
        return [(lat, lon) for lat, lon, _ in given], [name for _, _, name in given]
    home = home_of_preset(params.memory_preset_params)
    pins, names = extract_trip_pins(
        [c for c in assembly_clips if home is None or not home.holds(c.latitude, c.longitude)],
        locale,
    )
    if not _leaves_from_home(params) and any(names):
        # The still map puts together what is too close on it, each at a place the trip was at.
        named = [(pin, name) for pin, name in zip(pins, names, strict=True) if name]
        return [pin for pin, _ in named], [name for _, name in named]
    address_of = None
    if config.network.geocoding and not params.privacy_mode:
        from immich_memories.analysis.places.geocoder import place_geocoder_for

        geocoder = place_geocoder_for(config)
        address_of = geocoder.address if geocoder is not None else None
    stops = group_trip_stops(pins, names, address_of)
    if not stops:
        # Nobody can name any stop: the intro still flies to the trip, just with no pins.
        return pins, [""] * len(pins)
    return [(stop.lat, stop.lon) for stop in stops], [stop.name for stop in stops]


def _still_timing(
    params: GenerationParams,
    stops: list[tuple[float, float]],
    names: list[str],
    clips: list[AssemblyClip],
) -> StillMapTiming | None:
    """Which stops stand on a map that stands still, and how they come: in the rhythm of the trip,
    as far as the film's own pictures say when it got to each."""
    from immich_memories.generate_canvas import resolve_generation_canvas
    from immich_memories.processing.join_policy import clip_facts
    from immich_memories.titles.map_still import main_stops
    from immich_memories.titles.trip_stops import stays

    if not stops or _leaves_from_home(params):
        return None
    been = stays(
        stops,
        [
            (*shot.place, shot.taken_at.timestamp())
            for shot in map(clip_facts, clips)
            if shot.place is not None and shot.taken_at is not None
        ],
    )
    canvas = resolve_generation_canvas(params)
    groups = {
        group[0]: (min(been[stop].since for stop in group), min(group))
        for group in main_stops(stops, names, been, (canvas.width, canvas.height))
    }
    shown = sorted(groups, key=lambda stop: groups[stop])
    came = [groups[stop][0] for stop in shown]
    timing = StillMapTiming.of(len(shown), came if all(map(math.isfinite, came)) else ())
    return replace(timing, stops=tuple(shown))


def _leaves_from_home(params: GenerationParams) -> bool:
    """Whether the trip's opening is a flight, which starts at home."""
    preset = params.memory_preset_params
    return preset.get("home_lat") is not None and preset.get("home_lon") is not None


def announce_title_source(
    title_screens: TitleScreenSettings, run_tracker: RunTracker, *, quoted: bool = True
) -> None:
    """Log, once, which source produced the opening title, and store it on the run.

    A template title is not built until the title screen renders, so the line
    names the template rather than quoting text it does not have yet. A render worker
    does not quote it (`quoted=False`): a trip's title is a place name, and the app's.
    """
    source = title_screens.title_source
    shown = title_screens.trip_title_text or title_screens.title_override
    text = repr(shown) if quoted else "the app's text"
    logger.info("Opening title from %s: %s", source, text if shown else "the template")
    run_tracker.record_title_source(source)


def apply_map_tile_policy(settings: TitleScreenSettings) -> TitleScreenSettings:
    """Without tiles, a trip opens on the ordinary card carrying the trip title.

    Dropping `trip_locations` is what stands the fly-over down: the inserter
    reads it to decide whether an opening is a map at all. The trip title is the
    one line the viewer would otherwise lose, so it becomes the card's title.
    """
    if settings.map_tiles or settings.memory_type != "trip":
        return settings
    if settings.trip_locations and settings.trip_title_text and not settings.title_override:
        settings.title_override = settings.trip_title_text
    settings.trip_locations = None
    return settings


def create_assembler(
    settings: AssemblySettings,
    config: Config,
    *,
    probe_cache: ProbeCache | None = None,
):
    """Create a VideoAssembler with the given settings."""
    from immich_memories.processing.video_assembler import VideoAssembler

    return VideoAssembler(
        settings,
        default_transition_duration=config.defaults.transition_duration,
        default_resolution=config.output.resolution_tuple,
        probe_cache=probe_cache,
    )


def _music_phase_requested(params: GenerationParams) -> bool:
    """Return whether music resolution represents tracked phase work."""
    from immich_memories.generate_music import music_config_available

    return not params.no_music and (
        params.music_path is not None or music_config_available(params.config)
    )


def _complete_music_failure(
    exc: Exception,
    *,
    config: Config,
    run_tracker: RunTracker,
    phase_started: bool,
) -> MusicPhaseResult:
    """Finish optional music work without invalidating the base video."""
    from immich_memories.generate_music import MusicPhaseResult, optional_music_warning

    if not phase_started:
        run_tracker.start_phase("music", 1)
    warning = optional_music_warning(exc, config)
    # The run keeps the code; the log and the phase's error list read in English.
    logger.warning("%s", render_warning(warning))
    run_tracker.complete_phase(
        items_processed=0,
        errors=[{"error": render_warning(warning)}],
    )
    return MusicPhaseResult(applied=False, warning=warning)


def _assembled_video_timing(result_path: Path) -> tuple[float | None, float]:
    """Read the film's length (the music target) and cadence clock from the finished film.

    A failed probe preserves the optional-music fallback and the default frame rate.
    """
    from immich_memories.processing.probe_cache import ProbeCache, ProbeError

    try:
        probe = ProbeCache().get(result_path)
    except (OSError, ValueError, ProbeError):
        return None, 30
    duration = probe.duration_seconds
    return (duration if duration > 0 else None), (probe.fps if probe.fps > 0 else 30)


@timed("render.music.generate")
def run_music_phase(
    params: GenerationParams,
    assembly_clips: list[AssemblyClip],
    result_path: Path,
    run_output_dir: Path,
    run_tracker: RunTracker,
    *,
    encoding_plan: EncodingPlan,
    mute_windows: list[tuple[float, float]] | None = None,
    lift_windows: list[tuple[float, float]] | None = None,
    source: MusicSource = MusicSource.AUTO,
    music: FilmMusic | None = None,
) -> MusicPhaseResult:
    """Resolve and apply music to the assembled video.

    ``music`` is the track made before the film was drawn (`generate_music_first`); it is
    mixed as it is. Without it, the music is resolved from the finished film.
    """
    from immich_memories.generate_music import (
        MusicPhaseResult,
        apply_music_file,
        resolve_music,
        transition_overlap_seconds,
    )

    if music is not None:
        return _mix_film_music(
            params, music, result_path, run_tracker, encoding_plan, mute_windows, lift_windows
        )

    def _report_fn(phase: str, progress: float, msg: str) -> None:
        if params.progress_callback:
            params.progress_callback(phase, progress, msg)

    phase_started = _music_phase_requested(params)
    if phase_started:
        # WHY: resolve_music performs the expensive model generation and
        # optional stem separation, so the phase must include that work.
        run_tracker.start_phase("music", 1)
    try:
        with TemporaryDirectory(prefix=".music-work-", dir=run_output_dir) as music_work:
            video_duration, fps = _assembled_video_timing(result_path)
            selection = resolve_music(
                config=params.config,
                music_path=params.music_path,
                no_music=params.no_music,
                assembly_clips=assembly_clips,
                run_output_dir=run_output_dir,
                work_dir=Path(music_work),
                memory_type=params.memory_type,
                report_fn=_report_fn,
                transition_overlap=transition_overlap_seconds(
                    params.transition, params.transition_duration
                ),
                source=source,
                editorial_attempt_dir=params.editorial_attempt_dir,
                video_duration=video_duration,
                fps=fps,
            )
            if not selection.path:
                return _complete_music_without_track(selection.warning, phase_started, run_tracker)
            _report_fn("music", 0.9, coded(Stage.RENDER_MUSIC_MIX))
            if not phase_started:
                # Defensive fallback for custom resolvers that produce a track
                # without an explicit path or configured generation backend.
                run_tracker.start_phase("music", 1)
                phase_started = True
            apply_music_file(
                result_path,
                selection.path,
                params.music_volume,
                encoding_plan,
                mute_windows=mute_windows,
                lift_windows=lift_windows,
                stems=selection.stems,
                ending_seconds=_ending_seconds(params),
            )
    except Exception as exc:  # WHY: optional music must not invalidate the base artifact
        return _complete_music_failure(
            exc,
            config=params.config,
            run_tracker=run_tracker,
            phase_started=phase_started,
        )
    run_tracker.complete_phase(items_processed=1)
    return MusicPhaseResult(applied=True, warning=selection.warning)


def _ending_seconds(params: GenerationParams) -> float:
    """How long the film's ending card lasts, 0.0 when it has none."""
    if params.timeline_plan is not None:
        return params.timeline_plan.ending_duration
    titles = params.config.title_screens
    return titles.ending_duration if titles.enabled else 0.0


def _mix_film_music(
    params: GenerationParams,
    music: FilmMusic,
    result_path: Path,
    run_tracker: RunTracker,
    encoding_plan: EncodingPlan,
    mute_windows: list[tuple[float, float]] | None,
    lift_windows: list[tuple[float, float]] | None,
) -> MusicPhaseResult:
    """Mix the music made before the render into the drawn film."""
    from immich_memories.generate_music import MusicPhaseResult, apply_music_file

    if music.recorded is not None:
        return _play_recordings(params, music, result_path, run_tracker, encoding_plan)
    selection = music.selection
    if not selection.path:
        return MusicPhaseResult(applied=False, warning=selection.warning)
    if params.progress_callback:
        params.progress_callback("music", 0.9, coded(Stage.RENDER_MUSIC_MIX))
    try:
        apply_music_file(
            result_path,
            selection.path,
            params.music_volume,
            encoding_plan,
            mute_windows=mute_windows,
            lift_windows=lift_windows,
            stems=selection.stems,
            ending_seconds=_ending_seconds(params),
            beats=music.beats,
        )
    except Exception as exc:  # WHY: optional music must not invalidate the base artifact
        return _complete_music_failure(
            exc, config=params.config, run_tracker=run_tracker, phase_started=False
        )
    return MusicPhaseResult(applied=True, warning=selection.warning)


def _play_recordings(
    params: GenerationParams,
    music: FilmMusic,
    result_path: Path,
    run_tracker: RunTracker,
    encoding_plan: EncodingPlan,
) -> MusicPhaseResult:
    """Give the drawn film the music recorded there, in place of its clips' separate sounds."""
    from immich_memories.generate_music import MusicPhaseResult, replace_sound
    from immich_memories.generate_recorded_music import cut_to_film

    assert music.recorded is not None
    try:
        with TemporaryDirectory(prefix=".recorded-", dir=result_path.parent) as work:
            seconds, _ = _assembled_video_timing(result_path)
            if seconds is None:
                raise ValueError("The drawn film's length could not be read")
            sound = cut_to_film(
                music.recorded,
                result_path,
                music.shot_times,
                seconds,
                _ending_seconds(params),
                Path(work) / "soundtrack.wav",
            )
            replace_sound(result_path, sound, encoding_plan)
    except Exception as exc:  # WHY: optional music must not invalidate the base artifact
        return _complete_music_failure(
            exc, config=params.config, run_tracker=run_tracker, phase_started=False
        )
    return MusicPhaseResult(applied=True)


def _complete_music_without_track(
    warning: str | None, phase_started: bool, run_tracker: RunTracker
) -> MusicPhaseResult:
    from immich_memories.generate_music import MusicPhaseResult

    if phase_started:
        run_tracker.complete_phase(
            items_processed=0, errors=[{"error": render_warning(warning)}] if warning else []
        )
    return MusicPhaseResult(applied=False, warning=warning)


@timed("delivery")
def upload_to_immich(
    client: SyncImmichClient,
    video_path: Path,
    album_name: str | None,
    captured_at: datetime | None = None,
    label: FilmLabel | None = None,
) -> dict:
    result = client.upload_memory(
        video_path=video_path, album_name=album_name, captured_at=captured_at, label=label
    )
    if result.get("asset_id"):
        logger.info("Uploaded to Immich: asset=%s, album=%s", result["asset_id"], album_name)
    for warning in result.get("warnings", []):
        logger.warning("%s", render_warning(str(warning)))
    return result
