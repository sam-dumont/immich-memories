"""Render a saved cut, or one of its revisions, without selecting anything again.

`immich-memories runs render` and the web client's export both come here, and from here to
`generate_memory`, the same engine a fresh `generate` ends in. The cut's own render inputs are
read back (see `processing/render_inputs.py`), the revision's edits go through the owner-edit
projection, and the film is recorded as a new run on the same attempt.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.analysis.events.film import event_in_store
from immich_memories.api.access_clients import AccessBoundClient
from immich_memories.api.models import VideoClipInfo
from immich_memories.config.models.render import FadeColor, TitleStyleMode
from immich_memories.db import open_store
from immich_memories.filename_builder import (
    album_film_path,
    build_memory_output_path,
    name_after_recipe,
)
from immich_memories.generate import GenerationParams, generate_memory
from immich_memories.memory_types.holiday_params import kept_title_stands, with_the_cuts_holiday
from immich_memories.operations.phases import OperationalPhase
from immich_memories.operations.revision_render import RenderUnavailable, project_revision
from immich_memories.processing.editorial_timing import timing_policy_for_params
from immich_memories.processing.encoding_plan import resolve_output_selection
from immich_memories.processing.output_canvas import (
    counted_orientation,
    hardware_hevc_available,
    orientation_of,
    resolve_output_canvas,
    voting_clips,
)
from immich_memories.processing.render_inputs import (
    CutTitles,
    RenderInputs,
    read_cut_titles,
    read_render_inputs,
)
from immich_memories.processing.screen_fill import FILLED, film_scale_mode
from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_stories import read_film_stories
from immich_memories.titles.film_subtitle import subtitle_reader
from immich_memories.titles.film_title import has_an_event_title, resolve_film_title

if TYPE_CHECKING:
    from collections.abc import Callable

    from immich_memories.analysis.clips.motion_rendering import MotionRendering
    from immich_memories.api.models import Asset
    from immich_memories.api.sync_client import SyncImmichClient
    from immich_memories.config.loader import Config
    from immich_memories.operations.cut_revisions import CutRevision
    from immich_memories.processing.added_material import LiveMotion
    from immich_memories.processing.output_canvas import Orientation
    from immich_memories.tracking.models import RunMetadata


@dataclass(frozen=True)
class CutRenderRequest:
    """The output choices a render makes, the same ones `generate` takes; None means config."""

    title: str | None = None
    subtitle: str | None = None
    llm_title: bool | None = None
    transition: str | None = None
    fade_color: FadeColor | None = None
    title_style: TitleStyleMode | None = None
    output_resolution: str | None = None
    output_orientation: str | None = None
    scale_mode: str | None = None
    output_format: str | None = None
    quality: str | None = None
    add_date_overlay: bool = False
    add_place_overlay: bool = False
    privacy_mode: bool = False
    music_path: Path | None = None
    recorded_music: bool | None = None
    music_volume: float = 1.0
    no_music: bool = False
    original_audio: bool = True
    upload: bool = False
    album: str | None = None


def _fetcher(client: SyncImmichClient | None) -> Callable[[str], VideoClipInfo | None]:
    def fetch(asset_id: str) -> VideoClipInfo | None:
        if client is None:
            return None
        asset = client.get_asset(asset_id)
        return VideoClipInfo(
            asset=asset,
            duration_seconds=asset.duration_seconds or 0.0,
            width=asset.width,
            height=asset.height,
        )

    return fetch


def _live_motion(config: Config, client: SyncImmichClient | None) -> LiveMotion:
    """Stitch an added Live Photo with its neighbours the way a cut stitches its Live shots.

    It plays as motion only when the stitch, or failing that its own clip, lasts the motion
    floor and moves (`clips.added_live_motion`, #2453); otherwise it holds its still.
    """

    def stitch(asset: Asset) -> MotionRendering | None:
        if client is None or not asset.live_photo_video_id:
            return None
        from immich_memories.analysis.clips.added_live_motion import added_live_motion
        from immich_memories.analysis.clips.live_clock_offsets import BankedClockOffsets

        def offsets(companions):
            return BankedClockOffsets(
                store=None, companions=companions, fetch=client.get_video_playback
            )

        return added_live_motion(
            asset,
            config,
            nearby=lambda picture: _nearby_photos(client, config, picture),
            companion=lambda video_id: _companion(client, video_id),
            clock_offsets=offsets,
            residual=lambda video_id: _residual(client, video_id),
        )

    return stitch


def _nearby_photos(client: SyncImmichClient, config: Config, asset: Asset) -> list[Asset]:
    """The photos shot around an added picture, wide enough for a burst it belongs to."""
    reach = timedelta(seconds=3 * config.analysis.live_photo_merge_window_seconds)
    taken = asset.file_created_at
    return client.get_photos_for_date_range(DateRange(taken - reach, taken + reach))


def _companion(client: SyncImmichClient, video_id: str) -> Asset | None:
    from immich_memories.api.immich import ImmichAPIError

    try:
        return client.get_asset(video_id)
    except ImmichAPIError:
        return None  # a neighbour whose video is gone leaves the stitch, not the render


def _residual(client: SyncImmichClient, video_id: str) -> float | None:
    """How much one Live video moves, measured on its playback; None when unreadable."""
    import httpx

    from immich_memories.analysis.clips.motion_facts import measure_motion
    from immich_memories.api.immich import ImmichAPIError

    try:
        value = measure_motion(client.get_video_playback(video_id)).get("residual")
    except (ImmichAPIError, httpx.HTTPError, OSError, ValueError):
        return None
    return None if value is None else float(value)


def saved_window(run: RunMetadata) -> DateRange:
    """The window a saved run was cut from; its creation day when it recorded none."""
    start = run.date_range_start or run.created_at.date()
    end = run.date_range_end or start
    return DateRange(datetime.combine(start, time.min), datetime.combine(end, time.max))


def _params(
    config: Config, client: SyncImmichClient | None, run: RunMetadata, policy: dict[str, Any]
) -> GenerationParams:
    return GenerationParams(
        clips=[],
        output_path=config.output.output_path,
        config=config,
        client=client,
        transition=policy["transition"],
        transition_duration=policy["transition_duration"],
        memory_type=run.memory_type,
        person_name=run.person_name,
        person_names=run.people,
        date_start=run.date_range_start,
        date_end=run.date_range_end,
        memory_key_override=run.memory_key,
        memory_category=run.memory_category,
        memory_people=run.memory_people,
        target_duration_seconds=policy["target_seconds"],
        map_seconds=policy.get("map_seconds", 0.0),
        include_photos=False,
        completed_operational_phase=OperationalPhase.SELECTION,
    )


def _apply_request(
    params: GenerationParams,
    request: CutRenderRequest,
    run: RunMetadata,
    date_range: DateRange,
    cut_clips: list[VideoClipInfo],
    saved: CutTitles | None,
) -> None:
    config = params.config
    if request.fade_color is not None:
        config.title_screens = config.title_screens.model_validate(
            config.title_screens.model_dump() | {"fade_color": request.fade_color}
        )
    if request.title_style is not None:
        config.title_screens = config.title_screens.model_validate(
            config.title_screens.model_dump() | {"style_mode": request.title_style}
        )
    params.memory_preset_params = with_the_cuts_holiday(
        saved.preset_params if saved is not None else {},
        memory_type=run.memory_type,
        start=run.date_range_start,
        end=run.date_range_end,
        config=config,
    )
    params.transition = request.transition or params.transition
    params.output_resolution = request.output_resolution
    params.output_orientation = request.output_orientation
    params.scale_mode = _look(request, params)
    params.output_format = request.output_format
    if request.quality:
        # As generate does: the flag overrides the config, and the preset decides the CRF.
        config.output = config.output.with_quality(request.quality)
    params.add_date_overlay = request.add_date_overlay
    params.add_place_overlay = request.add_place_overlay
    params.privacy_mode = request.privacy_mode
    params.music_path = request.music_path
    params.recorded_music = request.recorded_music
    params.music_volume = request.music_volume
    params.no_music = request.no_music
    params.original_audio = request.original_audio
    params.upload_enabled = request.upload
    params.upload_album = request.album or config.upload.album_name
    renamed, event = _renamed_event(config, run, cut_clips, saved)
    if saved is not None and not renamed and _keep_title(saved, request, run):
        params.title, params.subtitle, params.title_source = (
            saved.title,
            request.subtitle or saved.subtitle,
            saved.source,
        )
        return
    params.title, params.subtitle, source = resolve_film_title(
        enabled=request.llm_title,
        # A special day whose event was cleared goes back to its catalogue title.
        title_override=request.title
        or (saved.preset_params.get("title") if saved and renamed else None),
        subtitle_override=request.subtitle,
        clips=cut_clips,
        config=config,
        memory_type=run.memory_type,
        date_range=date_range,
        person_names=list(run.memory_people),
        memory_preset_params=params.memory_preset_params,
        stories=read_film_stories(params.editorial_attempt_dir),
        subtitle_reader=subtitle_reader(config, params.editorial_attempt_dir),
        event=None if request.privacy_mode else lambda: event,
        privacy_mode=request.privacy_mode,
    )
    params.title_source = source.value if source is not None else None


def _keep_title(saved: CutTitles, request: CutRenderRequest, run: RunMetadata) -> bool:
    """A public cut may have named the town or the event that a private outing must hide."""
    if (
        request.privacy_mode
        and saved.source != "override"
        and (saved.preset_params.get("occasion") or {}).get("kind") == "outing"
    ):
        return False
    return bool(
        saved.title
        and request.title is None is request.llm_title
        and kept_title_stands(saved.preset_params, memory_type=run.memory_type, source=saved.source)
    )


def _renamed_event(
    config: Config, run: RunMetadata, cut_clips: list[VideoClipInfo], saved: CutTitles | None
) -> tuple[bool, str | None]:
    """Whether the owner named or cleared the film's event since `generate` titled it, and the
    title the event gives now. A title somebody typed is never put aside for it."""
    if not has_an_event_title(run.memory_type):
        return False, None
    shown = {clip.asset.id: clip.asset.local_taken_at.date() for clip in cut_clips}
    by_owner, event = event_in_store(shown, open_store(config))
    kept = saved.source if saved is not None else None
    changed = by_owner and kept != "override" and (event is not None or kept == "event")
    return changed, event


def _look(request: CutRenderRequest, params: GenerationParams) -> str:
    """The cut's photos as asked, else as a new film would show them; a cut that was settled
    without effects has no plan, and keeps the look the settings say."""
    look = film_scale_mode(request.scale_mode, params.config)
    asked = request.scale_mode is not None
    if asked or look != FILLED or params.editorial_attempt_dir is None:
        return look
    try:
        planned = read_dynamic_plan(params.editorial_attempt_dir) is not None
    except (OSError, ValueError):
        planned = False
    return look if planned else str(params.config.defaults.scale_mode)


def _render_base_path(
    output_dir: Path, run: Any, date_range: Any, container: str, preset_params: dict[str, Any]
) -> Path:
    """The film's file name before the recipe hash.

    An album film is named after its album, as `generate --from-album` names it, whichever
    command renders it. A cut with no album name kept (a free-text subject pool) reuses the
    name its first render gave the run.
    """
    if run.memory_type == "album" or preset_params.get("album_id"):
        if album_name := preset_params.get("album_name"):
            return album_film_path(output_dir, album_name, container)
        if run.output_path:
            return (output_dir / Path(run.output_path).name).with_suffix(f".{container}")
    return build_memory_output_path(
        output_dir=output_dir,
        person_names=list(run.memory_people),
        memory_type=run.memory_type,
        date_range=date_range,
        container=container,
    )


def _made_orientation(inputs: RenderInputs, config: Config) -> Orientation:
    """The orientation the cut was made with: the one it recorded, else, for a cut made
    before it was recorded, the one most of its shots have, which decided it then."""
    if inputs.orientation in {"landscape", "portrait", "square"}:
        return cast("Orientation", inputs.orientation)
    configured = orientation_of(config.output.resolution_tuple)
    return counted_orientation(voting_clips(inputs.clips, inputs.selections), configured)


def render_saved_cut(
    *,
    config: Config,
    client: SyncImmichClient | None,
    run: RunMetadata,
    attempt_dir: Path,
    revision: CutRevision | None,
    request: CutRenderRequest,
    progress_callback: Callable[[str, float, str], None] | None = None,
    phase_callback: Callable[[Any], None] | None = None,
) -> Path:
    """Render this cut (or revision) through `generate_memory`; return the film's path."""
    inputs = read_render_inputs(attempt_dir)
    if inputs is None:
        raise RenderUnavailable(
            "This cut was made before a cut kept its render inputs. Cut again to render it."
        )
    if isinstance(client, AccessBoundClient):
        from immich_memories.analysis.sources.snapshot import frozen_access

        # A household cut renders the copies it chose, each through the account that read it.
        client.routes.learn(clip.asset for clip in inputs.clips)
        client.routes.pin(frozen_access(attempt_dir))
    date_range = saved_window(run)
    # WHY: per-film output choices must not mutate the process-wide saved defaults.
    params = _params(config.model_copy(deep=True), client, run, inputs.binding["policy"])
    params.editorial_attempt_dir = attempt_dir
    params.progress_callback = progress_callback
    params.phase_callback = phase_callback
    _apply_request(
        params, request, run, date_range, list(inputs.clips), read_cut_titles(attempt_dir)
    )
    projection = project_revision(
        attempt_dir,
        revision,
        _fetcher(client),
        timing_policy_for_params(params),
        live_motion=_live_motion(config, client),
    )
    # The owner's edits may have made the film longer; the render asks for the length they need.
    params.target_duration_seconds = projection.binding["policy"]["target_seconds"]
    params.clips = list(projection.clips)
    params.editorial_selections = projection.selections
    params.clip_segments = projection.segments
    params.timeline_plan = projection.timeline
    params.editorial_render_timing = projection.binding
    if request.output_orientation in {None, "auto"}:
        params.output_canvas = resolve_output_canvas(
            resolution=request.output_resolution,
            orientation=_made_orientation(inputs, config),
            configured_resolution=config.output.resolution_tuple,
            clips=voting_clips(params.clips, projection.selections),
            hardware_hevc=lambda: hardware_hevc_available(config),
        )
    container = resolve_output_selection(
        config_codec=config.output.codec,
        config_container=config.output.format,
        format_override=request.output_format,
    ).container
    params.output_path = name_after_recipe(
        _render_base_path(
            config.output.output_path,
            run,
            date_range,
            container,
            params.memory_preset_params,
        ),
        selected_clips=params.clips,
        clip_segments=params.clip_segments,
        editorial_selections=params.editorial_selections,
        memory_type=run.memory_type,
        date_range=date_range,
        target_duration=projection.timeline.target_duration,
    )
    if projection.record is not None:
        from immich_memories.store.owner_edits import keep_owner_edits

        # `runs why` finds a revision's edits by the attempt they were made to (#871).
        params.editorial_owner_edits = {**projection.record, "edit_id": uuid4().hex}
        keep_owner_edits(
            open_store(config),
            params.editorial_owner_edits,
            film=params.output_path,
            attempt=attempt_dir,
        )
    return _render_as_new_run(config, run, params)


def _render_as_new_run(config: Config, run: RunMetadata, params: GenerationParams) -> Path:
    from immich_memories.automation.notifications import (
        run_completion_details,
        run_film_title,
        send_configured_notification,
    )
    from immich_memories.free_text.trace import carry_to_render
    from immich_memories.tracking.run_observations import observe_render
    from immich_memories.tracking.span_store import SpanStore

    # The film is a new run: it opens its observations here, so the cut's request joins them.
    started = monotonic()
    with observe_render(config):
        carry_to_render(SpanStore(open_store(config)).diagnostics(run.run_id))
        path = generate_memory(params)
    try:
        warnings, asset_url = run_completion_details(config, params.editorial_attempt_dir)
        send_configured_notification(
            config,
            params.memory_type or "unknown",
            success=True,
            duration_seconds=monotonic() - started,
            output_path=str(path),
            warnings=warnings,
            immich_asset_url=asset_url,
            film_title=run_film_title(config, params.editorial_attempt_dir),
        )
    except (OSError, RuntimeError, SQLAlchemyError):
        # The film is already complete; delivery trouble must not mark it as failed.
        logging.getLogger(__name__).warning("Could not send saved-render completion notification")
    return path
