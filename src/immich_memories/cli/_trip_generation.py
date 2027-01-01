"""Trip memory generation for the CLI.

Handles trip detection, selection, and per-trip video generation.
"""

from __future__ import annotations

import logging
import sys
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import click

from immich_memories.analysis.places.trip_detection import DetectedTrip, haversine_km
from immich_memories.analysis.sources.live_photos import drop_live_photo_components
from immich_memories.cli._asset_fetch import fetch_videos
from immich_memories.cli._helpers import console, print_error, print_info, print_success
from immich_memories.cli._pipeline_runner import run_pipeline_and_generate
from immich_memories.filename_builder import safe_slug
from immich_memories.memory_types.date_builders import build_trip
from immich_memories.music_choice import is_file
from immich_memories.processing.encoding_plan import resolve_output_selection
from immich_memories.tracking.timed import timed

if TYPE_CHECKING:
    from immich_memories.api.immich import SyncImmichClient
    from immich_memories.api.models import Asset
    from immich_memories.cli._live_display import ProgressDisplay
    from immich_memories.cli.runs_album import AlbumRequest
    from immich_memories.config.loader import Config
    from immich_memories.timeperiod import DateRange

logger = logging.getLogger(__name__)


def _filter_photos_near_trip(
    photos: list[Asset], trip: DetectedTrip, config: Config
) -> list[Asset]:
    """Keep only geotagged photos near the trip centroid (>min_distance_km from home)."""
    home_lat = config.trips.homebase_latitude
    home_lon = config.trips.homebase_longitude
    min_km = config.trips.min_distance_km

    result = []
    for p in photos:
        exif = p.exif_info
        if not exif or exif.latitude is None or exif.longitude is None:
            continue
        dist_from_home = haversine_km(home_lat, home_lon, exif.latitude, exif.longitude)
        if dist_from_home >= min_km:
            result.append(p)

    dropped = len(photos) - len(result)
    if dropped:
        logger.info(
            f"Trip photo filter: kept {len(result)}, dropped {dropped} (no GPS or near home)"
        )
    return result


def resolve_music_arg(music: str | None) -> str | None:
    """Resolve --music CLI argument to a file path, a word that says what to play, or None.

    "auto" or None means let generate_memory() decide based on config.
    A file path is validated to exist.
    """
    if not music or music == "auto":
        return None
    if not is_file(music):
        return music
    if not Path(music).exists():
        print_error(f"Music file not found: {music}")
        sys.exit(1)
    return music


def trip_preset_params(trip: DetectedTrip, config: Config) -> dict[str, object]:
    """What a trip film is told of its trip: where, when, and the home it leaves from."""
    return {
        "location_name": trip.location_name,
        "location_kind": trip.location_kind,
        "trip_start": trip.start_date,
        "trip_end": trip.end_date,
        "home_lat": config.trips.homebase_latitude,
        "home_lon": config.trips.homebase_longitude,
    }


def trip_output_path(
    output_path: Path, trip: DetectedTrip, container: str, *, explicit: bool, several: bool
) -> Path:
    """Where one trip's film goes.

    An `--output` the user typed is honoured: one trip is written exactly there, several keep
    its name as a prefix so each gets its own file beside it. Without one, a trip is named
    after itself.
    """
    slug = safe_slug(trip.location_name, max_length=30) or "trip"
    day = trip.start_date.isoformat()
    if explicit and not several:
        return output_path
    if explicit:
        return output_path.parent / f"{output_path.stem}-{slug}_{day}.{container}"
    return output_path.parent / f"trip_{slug}_{day}.{container}"


def _print_trip_result(
    *,
    dry_run: bool,
    location_name: str,
    result_path: Path,
    should_upload: bool,
    album_name: str | None,
    no_render: bool = False,
) -> None:
    """Report trip planning without claiming an artifact or upload exists."""
    if dry_run or no_render:
        print_success(f"Trip plan complete: {location_name}")
        return
    print_success(f"Trip video: {result_path}")
    if should_upload:
        print_success(f"Uploaded to Immich (album: {album_name or 'none'})")


def _has_trusted_automation_identity(
    source: str,
    memory_key: str | None,
    memory_category: str | None,
) -> bool:
    """Return whether hidden context identifies an automation trip candidate."""
    return source == "auto" and bool(memory_key) and memory_category == "trip"


def _exact_trip_match_error(start: date, end: date, match_count: int) -> click.ClickException:
    if match_count == 0:
        message = f"No detected trip exactly matches {start.isoformat()} to {end.isoformat()}"
    else:
        message = (
            f"Exact trip range {start.isoformat()} to {end.isoformat()} found "
            f"{match_count} detected trips; expected exactly one"
        )
    return click.ClickException(message)


def _select_requested_trips(
    trips: list[DetectedTrip],
    *,
    trip_index: int | None,
    all_trips: bool,
    month: int | None,
    near_date: str | None,
    requested_start: date | None,
    requested_end: date | None,
    source: str,
    memory_key: str | None,
    memory_category: str | None,
) -> list[DetectedTrip]:
    """Select one exact automation trip or preserve the manual selectors."""
    exact_automation_request = _has_trusted_automation_identity(
        source,
        memory_key,
        memory_category,
    )
    if exact_automation_request and requested_start is not None and requested_end is not None:
        exact_matches = [
            trip
            for trip in trips
            if trip.start_date == requested_start and trip.end_date == requested_end
        ]
        if len(exact_matches) != 1:
            raise _exact_trip_match_error(requested_start, requested_end, len(exact_matches))
        return exact_matches

    from immich_memories.cli._trip_display import select_trips

    try:
        return select_trips(trips, trip_index, all_trips, month=month, near_date=near_date)
    except ValueError as e:
        print_error(str(e))
        sys.exit(1)


@timed("discovery")
def _fetch_trip_media(
    client: SyncImmichClient,
    progress: ProgressDisplay,
    trip: DetectedTrip,
    trip_date_range: DateRange,
    config: Config,
    *,
    use_photos: bool,
) -> tuple[list, list]:
    trip_assets = fetch_videos(
        client=client,
        progress=progress,
        date_ranges=[trip_date_range],
        person_ids=[],
    )
    trip_photos: list = []
    if use_photos:
        all_photos = client.get_photos_for_date_range(trip_date_range)
        # WHY: photos are fetched by date only — filter to geotagged ones
        # near the trip centroid so home photos don't leak into trip memories
        trip_photos = _filter_photos_near_trip(all_photos, trip, config)
    # A Live Photo's video half belongs to its still, not to the video pool.
    return drop_live_photo_components(trip_assets, trip_photos), trip_photos


def handle_trip_generation(
    *,
    client: SyncImmichClient,
    config: Config,
    progress: ProgressDisplay,
    year: int,
    month: int | None,
    trip_index: int | None,
    all_trips: bool,
    near_date: str | None,
    person_names: list[str],
    output_path: Path,
    use_live_photos: bool,
    use_photos: bool,
    transition: str | None,
    music: str | None,
    music_volume: float,
    no_music: bool,
    original_audio: bool = True,
    resolution: str,
    scale_mode: str | None,
    output_format: str | None,
    add_date: bool,
    add_place: bool,
    keep_intermediates: bool,
    privacy_mode: bool,
    title_override: str | None,
    subtitle_override: str | None,
    llm_title: bool | None = None,
    upload_to_immich: bool | None,
    album: str | None,
    duration: float | int | None = None,
    duration_source: str | None = None,
    requested_start: date | None = None,
    requested_end: date | None = None,
    source: str = "manual",
    memory_key: str | None = None,
    memory_category: str | None = None,
    automation_attempt_id: str | None = None,
    orientation: str = "auto",
    dry_run: bool = False,
    no_render: bool = False,
    cut_album: AlbumRequest | None = None,
    accept_any_provenance: bool = False,
    owner_required_asset_ids: tuple[str, ...] = (),
    owner_excluded_asset_ids: tuple[str, ...] = (),
    explicit_output: bool = False,
) -> None:
    """Detect trips, select, and generate video for each."""
    from immich_memories.cli._trip_display import (
        format_trips_table,
        run_trip_detection,
    )

    trips = run_trip_detection(client, config, year, progress, person_names)
    selected = _select_requested_trips(
        trips,
        trip_index=trip_index,
        all_trips=all_trips,
        month=month,
        near_date=near_date,
        requested_start=requested_start,
        requested_end=requested_end,
        source=source,
        memory_key=memory_key,
        memory_category=memory_category,
    )

    from immich_memories.i18n import resolve_film_locale

    trips_table = format_trips_table(trips, resolve_film_locale(config.title_screens.locale))
    if trips_table:
        progress.stop()
        console.print()
        console.print(trips_table)
        console.print()
    else:
        print_error("No trips detected for this year")
        sys.exit(1)

    if not selected:
        print_info(
            "Use --trip-index N, --month M, --near-date DATE, or --all-trips to select trip(s)"
        )
        return

    output_selection = resolve_output_selection(
        config_codec=config.output.codec,
        config_container=config.output.format,
        format_override=output_format,
    )

    for trip in selected:
        # The wizard's Trip card resolves the same span through build_trip via
        # the preset; sharing the builder is what keeps the two surfaces from
        # ending the last day a microsecond apart.
        trip_date_range = build_trip(trip.start_date, trip.end_date)
        trip_days = (trip.end_date - trip.start_date).days + 1
        trip_duration = float(duration) if duration is not None else None

        trip_output = trip_output_path(
            output_path,
            trip,
            output_selection.container,
            explicit=explicit_output,
            several=len(selected) > 1,
        )

        console.print(
            f"[bold cyan]Generating trip:[/bold cyan] {trip.location_name} "
            f"({trip.start_date} to {trip.end_date}, {trip_days} days, {trip.asset_count} assets)"
        )

        trip_assets, trip_photos = _fetch_trip_media(
            client, progress, trip, trip_date_range, config, use_photos=use_photos
        )

        if not trip_assets and not trip_photos:
            print_error(f"No content found for trip: {trip.location_name}")
            continue

        resolved_music = resolve_music_arg(music)

        trip_preset = trip_preset_params(trip, config)

        result_path, should_upload, album_name = run_pipeline_and_generate(
            assets=trip_assets,
            photo_assets=trip_photos if use_photos else None,
            include_photos=use_photos and bool(trip_photos),
            use_live_photos=use_live_photos,
            client=client,
            config=config,
            progress=progress,
            duration=trip_duration,
            duration_source=duration_source,
            transition=transition,
            music=resolved_music,
            music_volume=music_volume,
            no_music=no_music,
            original_audio=original_audio,
            output_path=trip_output,
            output_resolution=resolution,
            output_orientation=orientation,
            scale_mode=scale_mode,
            output_format=output_format,
            add_date_overlay=add_date,
            add_place_overlay=add_place,
            debug_preserve_intermediates=keep_intermediates,
            privacy_mode=privacy_mode,
            title_override=title_override,
            subtitle_override=subtitle_override,
            llm_title=llm_title,
            memory_type="trip",
            person_names=person_names,
            date_range=trip_date_range,
            date_ranges=(trip_date_range,),
            upload_to_immich=upload_to_immich,
            album=album,
            memory_preset_params=trip_preset,
            source=source,
            memory_key=memory_key,
            memory_category=memory_category,
            automation_attempt_id=automation_attempt_id,
            dry_run=dry_run,
            no_render=no_render,
            cut_album=cut_album,
            accept_any_provenance=accept_any_provenance,
            owner_required_asset_ids=owner_required_asset_ids,
            owner_excluded_asset_ids=owner_excluded_asset_ids,
        )

        console.print()
        _print_trip_result(
            dry_run=dry_run,
            no_render=no_render,
            location_name=trip.location_name,
            result_path=result_path,
            should_upload=should_upload,
            album_name=album_name,
        )
