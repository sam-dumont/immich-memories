"""Album-mode generation: an Immich album is the candidate pool (#270)."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

from immich_memories.cli._helpers import console, print_error, print_info, print_success
from immich_memories.filename_builder import album_film_path
from immich_memories.timeperiod import DateRange
from immich_memories.tracking.timed import timed

# Immich's largest metadata search page.
_PAGE = 1000

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from immich_memories.analysis.places.trip_detection import DetectedTrip
    from immich_memories.analysis.sources.album import AlbumMedia
    from immich_memories.api.album_refs import AlbumRef
    from immich_memories.api.sync_client import SyncImmichClient
    from immich_memories.cli._live_display import ProgressDisplay
    from immich_memories.cli.runs_album import AlbumRequest
    from immich_memories.config.loader import Config
    from immich_memories.memory_types.registry import MemoryType


@dataclass(frozen=True)
class CuratedPool:
    """Pictures chosen for a written subject (`generate --ask`), filmed like an album of them."""

    name: str
    # The film's identity where an album would put its Immich id.
    ref: str
    asset_ids: tuple[str, ...]
    # The pool's first and last capture: the window its pictures are read from.
    window: DateRange
    # What the request asked left out, carried into the brief as a hard rule (#2061).
    excluded: tuple[str, ...] = ()
    # A named person the request excluded, by people-file id (#2061).
    excluded_person_ids: tuple[str, ...] = ()


def album_output_path(
    default_path: Path, album_name: str, container: str, *, explicit: bool = False
) -> Path:
    """Where the album's film goes: an `--output` the user typed, else a file named after it."""
    if explicit:
        return default_path
    return album_film_path(default_path.parent, album_name, container)


def _preset_params(
    resolved: AlbumRef, subject: str | None, curated: CuratedPool | None
) -> dict[str, object]:
    """The album's own name and id, plus a subject pool's written subject and whatever a
    free-text request asked left out (#2061).

    A curated pool's ``name`` is the pool's internal ref (`--ask`'s raw request for a
    subject pool, #2064): never a real Immich album name, so it is left off ``album_name``
    here -- otherwise it would ride into the title prompt as an "Album name in Immich" fact
    the model is free to echo verbatim, putting the English request back in the title by a
    different door.
    """
    params: dict[str, object] = {"album_id": resolved.id}
    if curated is None:
        params["album_name"] = resolved.name
    if subject:
        params["subject"] = subject
    if curated and curated.excluded:
        params["excluded_phrases"] = list(curated.excluded)
    if curated and curated.excluded_person_ids:
        params["excluded_person_ids"] = list(curated.excluded_person_ids)
    return params


def _trip_the_album_is(media: AlbumMedia, config: Config) -> DetectedTrip | None:
    """The trip this album is by the app's own trip rules, told to whoever runs it; else None."""
    from immich_memories.analysis.places.trip_detection import geocoder_for
    from immich_memories.analysis.sources.album_trip import album_trip

    assets = [*media.videos, *media.photos]
    trip = album_trip(assets, config.trips, geocoder=geocoder_for(config))
    if trip is None:
        return None
    days = (trip.end_date - trip.start_date).days + 1
    print_info(
        f"This album is a trip: {trip.location_name}, {trip.start_date} to {trip.end_date}, "
        f"{days} days. Filmed as a trip, with the album's pictures only"
    )
    return trip


def _trip_params(trip: DetectedTrip, config: Config) -> dict[str, object]:
    """The trip's own parameters, and how near home a picture of the album is no stop of it.

    A trip film leaves pictures from home out; an album's were chosen by a person, so they
    stay in the film and only the map and the location cards pass over them.
    """
    from immich_memories.cli._trip_generation import trip_preset_params

    return trip_preset_params(trip, config) | {"home_radius_km": config.trips.min_distance_km}


def _film_of(
    resolved: AlbumRef,
    media: AlbumMedia,
    config: Config,
    subject: str | None,
    curated: CuratedPool | None,
) -> tuple[MemoryType, dict[str, object]]:
    """The type of film this album makes, and its parameters: a trip's when it is one."""
    from immich_memories.memory_types.registry import MemoryType

    params = _preset_params(resolved, subject, curated)
    # A written subject says what the album is about, and a free-text pool is no album.
    trip = None if curated or subject else _trip_the_album_is(media, config)
    if trip is None:
        return MemoryType.ALBUM, params
    return MemoryType.TRIP, params | _trip_params(trip, config)


def handle_album_generation(
    *,
    client: SyncImmichClient,
    config: Config,
    progress: ProgressDisplay,
    album_ref: str,
    person_names: list[str],
    output_path: Path,
    use_live_photos: bool,
    use_photos: bool,
    transition: str,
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
    llm_title: bool | None = None,
    subtitle_override: str | None,
    upload_to_immich: bool | None,
    album: str | None,
    duration: float | int | None = None,
    duration_source: str | None = None,
    orientation: str = "auto",
    source: str = "manual",
    memory_key: str | None = None,
    memory_category: str | None = None,
    automation_attempt_id: str | None = None,
    dry_run: bool = False,
    no_render: bool = False,
    cut_album: AlbumRequest | None = None,
    accept_any_provenance: bool = False,
    owner_required_asset_ids: tuple[str, ...] = (),
    owner_excluded_asset_ids: tuple[str, ...] = (),
    subject: str | None = None,
    explicit_output: bool = False,
    curated: CuratedPool | None = None,
) -> None:
    """Generate one memory from the assets of a single Immich album.

    With a written `subject`, the album is a pool curated for it: its pictures stand on that
    subject (owner ruling 2026-09-28). A `curated` pool is read by asset id in place of an
    Immich album. An album that is one trip (`analysis/sources/album_trip.py`) is filmed as a
    trip over the same pictures, under the album's name, file name and memory key.
    """
    from immich_memories.cli._pipeline_runner import run_pipeline_and_generate
    from immich_memories.cli._trip_generation import resolve_music_arg
    from immich_memories.processing.encoding_plan import resolve_output_selection

    if curated is None:
        resolved, media = _read_album(
            client,
            album_ref,
            progress,
            config,
            use_live_photos=use_live_photos,
            use_photos=use_photos,
        )
    else:
        resolved, media = _read_pool(
            client, curated, config, use_live_photos=use_live_photos, use_photos=use_photos
        )
    if media.truncated:
        print_info(
            f"Album exceeds {config.analysis.max_album_assets} assets per type, "
            "using the most recent ones"
        )
    if media.date_range is None or not (media.videos or media.photos):
        print_error(f"No usable videos or photos in album: {resolved.name}")
        sys.exit(1)

    print_info(f"Album pool: {len(media.videos)} videos, {len(media.photos)} photos")

    memory_type, preset_params = _film_of(resolved, media, config, subject, curated)

    output_selection = resolve_output_selection(
        config_codec=config.output.codec,
        config_container=config.output.format,
        format_override=output_format,
    )
    album_output = album_output_path(
        output_path, resolved.name, output_selection.container, explicit=explicit_output
    )

    result_path, should_upload, album_name = run_pipeline_and_generate(
        assets=media.videos,
        photo_assets=media.photos or None,
        include_photos=use_photos and bool(media.photos),
        use_live_photos=use_live_photos,
        client=client,
        config=config,
        progress=progress,
        duration=float(duration) if duration is not None else None,
        duration_source=duration_source,
        transition=transition if transition != "smart" else config.defaults.transition,
        music=resolve_music_arg(music),
        music_volume=music_volume,
        no_music=no_music,
        original_audio=original_audio,
        output_path=album_output,
        output_resolution=resolution,
        output_orientation=orientation,
        scale_mode=scale_mode or config.defaults.scale_mode,
        output_format=output_format,
        add_date_overlay=add_date,
        add_place_overlay=add_place,
        debug_preserve_intermediates=keep_intermediates,
        privacy_mode=privacy_mode,
        # A real album's own name is the best title we have; an explicit --title still
        # wins. A curated (`--ask`) pool's name is the raw request, never a title (#2064):
        # it is left out here so the run asks the model, in the film's language, with the
        # guards every other route gets, and falls back to the dated template on refusal.
        title_override=title_override or (resolved.name if curated is None else None),
        llm_title=llm_title,
        subtitle_override=subtitle_override,
        memory_type=memory_type,
        person_names=person_names,
        date_range=media.date_range,
        date_ranges=(),
        upload_to_immich=upload_to_immich,
        album=album,
        memory_preset_params=preset_params,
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
    if dry_run:
        print_success(f"Album plan complete: {resolved.name}")
        return
    if no_render:
        print_success(f"Album selection complete; no video was created: {resolved.name}")
        return
    print_success(f"Album video: {result_path}")
    if should_upload:
        print_success(f"Uploaded to Immich (album: {album_name or 'none'})")


@timed("discovery")
def _read_album(
    client: SyncImmichClient,
    album_ref: str,
    progress: ProgressDisplay,
    config: Config,
    *,
    use_live_photos: bool,
    use_photos: bool,
) -> tuple[AlbumRef, AlbumMedia]:
    import click

    from immich_memories.analysis.sources.album import fetch_album_media
    from immich_memories.api.album_refs import AlbumNotFoundError, AmbiguousAlbumError

    task = progress.add_task(f"Resolving album: {album_ref}...", total=None)
    try:
        resolved = client.resolve_album(album_ref)
    except (AlbumNotFoundError, AmbiguousAlbumError) as exc:
        progress.update(task, completed=True)
        progress.stop()
        raise click.ClickException(str(exc)) from exc
    progress.update(task, completed=True)
    print_success(f"Album: {resolved.name} ({resolved.asset_count} assets)")
    media = fetch_album_media(
        client, resolved, config=config, use_live_photos=use_live_photos, use_photos=use_photos
    )
    return resolved, media


@timed("discovery")
def _read_pool(
    client: SyncImmichClient,
    pool: CuratedPool,
    config: Config,
    *,
    use_live_photos: bool,
    use_photos: bool,
) -> tuple[AlbumRef, AlbumMedia]:
    from immich_memories.api.album_refs import AlbumRef

    media = pool_media(
        client,
        pool.asset_ids,
        config,
        window=pool.window,
        use_live_photos=use_live_photos,
        use_photos=use_photos,
    )
    count = len(pool.asset_ids)
    print_success(f"Pool: {count} pictures")
    if missing := count - len(media.videos) - len(media.photos):
        print_info(f"{missing} pool pictures are not on Immich's timeline and are left out")
    return AlbumRef(id=pool.ref, name=pool.name, asset_count=count), media


def pool_media(
    client: SyncImmichClient,
    asset_ids: Sequence[str],
    config: Config,
    *,
    window: DateRange,
    use_live_photos: bool,
    use_photos: bool,
) -> AlbumMedia:
    """A curated pool's pictures read from Immich, split as an album's are.

    The one read of a pool: the film run and the rule preview before it see the same media.
    Immich has no read by many ids, so the pool's `window` is read in pages of 1,000 and the
    pool's pictures kept: one call per 1,000 pictures in the window, where one read per pool
    picture made 7,422 sequential calls for one pool. A picture Immich's timeline does not list (archived, hidden, locked, deleted) is
    not returned, as the source pass would refuse it anyway.
    """
    from immich_memories.analysis.sources.album import split_album_assets

    wanted = set(asset_ids)
    # The store's capture time and Immich's taken filter can sit in different time zones.
    margin = timedelta(days=1)
    assets = []
    page = 1
    while True:
        result = client.search_metadata(
            taken_after=window.start - margin,
            taken_before=window.end + margin,
            page=page,
            size=_PAGE,
        )
        assets += [asset for asset in result.all_assets if asset.id in wanted]
        if not result.next_page:
            break
        page += 1
    return split_album_assets(
        list({asset.id: asset for asset in assets}.values()),
        config=config,
        use_live_photos=use_live_photos,
        use_photos=use_photos,
    )
