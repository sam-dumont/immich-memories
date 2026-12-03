"""Pipeline orchestration for the generate command.

Bridges CLI to SmartPipeline + generate_memory: runs the editorial route over
the assets the CLI fetched, then generates the final video from its cut.
"""

from __future__ import annotations

import logging
import sys
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.audience.review_list import review_count
from immich_memories.analysis.llm import metrics as llm_metrics
from immich_memories.analysis.llm.usage_record import write_llm_usage
from immich_memories.analysis.runtime.duration_advisory import editorial_duration_warning
from immich_memories.cli._editorial_context import (
    build_editorial_context,
    narrow_to_special_event,
    resolve_editorial_pool,
)
from immich_memories.cli._helpers import (
    console,
    print_error,
    print_info,
    print_success,
    print_warning,
)
from immich_memories.cli._run_inputs import ResolvedRunInputs
from immich_memories.cli._run_summary import render_run_summary
from immich_memories.cli._run_timeline import configure_timeline, final_timeline
from immich_memories.cli.attempt_phase_reporter import AttemptPhaseReporter
from immich_memories.cli.declined_period import end_run_without_a_film, nothing_worth_a_film_message
from immich_memories.cli.film_length import copy_checks, sized_film
from immich_memories.cli.source_progress import SourceProgressReporter
from immich_memories.filename_builder import name_after_recipe
from immich_memories.operational_warnings import worded_for
from immich_memories.operations.run_index import run_id_for_attempt
from immich_memories.operations.storyboard import read_storyboard
from immich_memories.progress_text import stage_text
from immich_memories.timeperiod import DateRange
from immich_memories.tracking.timed import timed
from immich_memories.update_check import log_daily_update_notice

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from immich_memories.analysis.runtime.smart_pipeline import PipelineResult
    from immich_memories.api.immich import SyncImmichClient
    from immich_memories.cli._live_display import ProgressDisplay
    from immich_memories.config.loader import Config
    from immich_memories.processing.output_canvas import OutputCanvas
    from immich_memories.processing.timeline_budget import TimelinePlan


def _configure_output_canvas(
    *,
    clips: list,
    photo_assets: list | None,
    config: Config,
    output_resolution: str | None,
    output_orientation: str | None,
) -> OutputCanvas:
    """Resolve the one pixel canvas this run renders to."""
    from immich_memories.processing.output_canvas import (
        hardware_hevc_available,
        resolve_output_canvas,
    )

    planning_sources = [*clips, *(photo_assets or [])]
    return resolve_output_canvas(
        resolution=output_resolution,
        orientation=output_orientation,
        configured_resolution=config.output.resolution_tuple,
        clips=planning_sources,
        hardware_hevc=lambda: hardware_hevc_available(config),
    )


def _stops_before_rendering(*, dry_run: bool, no_render: bool) -> bool:
    """Whether this run ends at the plan instead of producing a file.

    Dry-run normally returns before selection. No-render reaches this boundary
    after the same story-first selection that a rendered memory uses.
    """
    return dry_run or no_render


def _merge_stored_album_exclusions(
    config: Config, owner_excluded_asset_ids: tuple[str, ...]
) -> tuple[str, ...]:
    """Exclusions every future selection must honour, on top of the explicit ones.

    Every `--create-album` run recorded the assets its cut picked. Those pictures
    must never be picked for another album: a picture that belongs to one album
    is not reused for a different one. The row dies with its run, so the exclusion
    dies with it too.
    """
    try:
        from immich_memories.db import open_store
        from immich_memories.tracking import RunDatabase

        stored = RunDatabase(open_store(config)).album_run_asset_ids()
    except Exception:  # WHY: a failed exclusion read must not take the run down
        logger.warning(
            "Could not load stored album exclusion set; using explicit ones only", exc_info=True
        )
        return owner_excluded_asset_ids
    if not stored:
        return owner_excluded_asset_ids
    merged = dict.fromkeys((*owner_excluded_asset_ids, *sorted(stored)))
    if len(merged) > len(owner_excluded_asset_ids):
        logger.info(
            "Excluding %d picture(s) already picked for a `--create-album` run",
            len(merged) - len(owner_excluded_asset_ids),
        )
    return tuple(merged)


def _add_selected_to_album(
    *,
    client,
    config: Config,
    run_id: str,
    title: str,
    memory_key: str | None,
    asset_ids: list[str],
) -> str:
    """Create (or join) the cut's album of the selected pictures and record it.

    This is what `--create-album` promises: the pictures the cut picked live in an Immich
    album, the run is marked completed with a synthetic output path marker (so the memory
    is not suggested again), and the asset ids are remembered so no later selection picks
    them for another album.
    """
    from immich_memories.db import open_store
    from immich_memories.tracking import RunDatabase

    if not asset_ids:
        print_info("No pictures were picked to add to an album.")
        return ""

    # Find an album with this name already, or create one. Creating on every run would
    # make a duplicate album each time; joining is the same shape for repeat cut-titling.
    album_id = None
    try:
        for album in client.get_albums():
            if isinstance(album, dict) and album.get("albumName") == title:
                album_id = album.get("id")
                break
        if album_id is None:
            album_id = client.create_album(title)
    except Exception as exc:
        print_error(f"Could not create album {title!r}: {exc}")
        sys.exit(1)

    try:
        client.add_assets_to_album(album_id, asset_ids)
    except Exception as exc:
        print_error(f"Could not add pictures to album {title!r}: {exc}")
        sys.exit(1)

    db = RunDatabase(open_store(config))
    db.record_album_run(
        run_id=run_id,
        album_name=title,
        album_id=album_id,
        asset_ids=asset_ids,
        memory_key=memory_key,
    )
    # Mark the run completed with a synthetic output path so the memory is not suggested
    # again (get_generated_memory_keys requires a completed run with a non-empty output).
    try:
        db.update_run_status(run_id, status="completed", output_path=f"album:{title}")
    except Exception:
        logger.warning(
            "Could not mark run %s complete with synthetic album marker", run_id, exc_info=True
        )

    print_success(f"Album: {title} ({len(asset_ids)} pictures)")
    return album_id


def _finish_without_rendering(
    *,
    pipeline_result: PipelineResult,
    timeline_plan: TimelinePlan,
    assets: list,
    photo_assets: list | None,
    config: Config,
    output_canvas: OutputCanvas,
    output_path: Path,
    memory_type: str | None,
    date_range: DateRange,
    should_upload: bool,
    album_name: str | None,
    music: str | None,
    no_music: bool,
    progress,
    task,
    title: str | None,
    subtitle: str | None,
    cut_run: dict,
    preset_params: dict | None = None,
    create_album: bool = False,
    album_client=None,
) -> tuple[Path, bool, str | None]:
    """Print the resolved plan, keep the cut as a run, and return without rendering.

    Selection has completed through the production story-first route; only the
    encode is missing. The cut is recorded as a run so it can be reviewed, revised
    and rendered later (`runs story`, the web client, `runs render`).
    """
    from immich_memories.api.models import AssetType
    from immich_memories.cli._generation_preview import (
        GenerationPreview,
        music_policy,
        print_cut_ending,
        print_generation_preview,
    )
    from immich_memories.free_text.trace import save_picks
    from immich_memories.titles.film_title import template_title

    selected_clips = pipeline_result.selected_clips
    # The cut is the run a report reads: without the picks it would say every picture
    # of the pool was "not picked" (#2141); a later render replaces them with its own.
    save_picks(clip.asset.id for clip in selected_clips)
    selected_photos = sum(clip.asset.type == AssetType.IMAGE for clip in selected_clips)
    template = template_title(
        config,
        memory_type=memory_type,
        date_range=date_range,
        person_name=cut_run.get("person_name"),
        preset_params=preset_params,
        years={clip.asset.local_taken_at.year for clip in selected_clips},
    )
    preview = GenerationPreview(
        memory_type=memory_type or "custom",
        date_range=date_range.description,
        video_candidates=len(assets),
        live_photo_candidates=sum(1 for photo in (photo_assets or []) if photo.live_photo_video_id),
        photo_candidates=len(photo_assets or []),
        selected_videos=len(selected_clips) - selected_photos,
        selected_photos=selected_photos,
        selected_duration=sum(end - start for start, end in pipeline_result.clip_segments.values()),
        timeline=timeline_plan,
        canvas=output_canvas,
        # A web cut's output path tracks progress; saved-cut renders use the configured directory.
        output_path=config.output.output_path / output_path.name,
        upload_intent=should_upload,
        music_policy=music_policy(config=config, music=music, no_music=no_music),
        title=title or template[0],
        subtitle=subtitle if title else template[1],
        sharing=config.defaults.sharing,
        film_pending=True,
    )
    print_generation_preview(preview)
    progress.update(task, completed=100)
    run_id = _keep_cut_as_run(
        config,
        _attempt_dir_of(pipeline_result),
        memory_type=memory_type,
        date_range=date_range,
        clips_analyzed=len(assets) + len(photo_assets or []),
        clips_selected=len(selected_clips),
        target_seconds=timeline_plan.target_duration,
        cut_run=cut_run,
    )
    if run_id:
        print_info(
            f"Kept the cut as run {run_id}: `runs story {run_id}` reads it, "
            f"`runs render {run_id}` renders it."
        )
    if create_album:
        if run_id:
            selected_asset_ids = [clip.asset.id for clip in selected_clips]
            _add_selected_to_album(
                client=album_client,
                config=config,
                run_id=run_id,
                title=title or template[0],
                memory_key=cut_run.get("memory_key"),
                asset_ids=selected_asset_ids,
            )
        else:
            print_warning(
                "--create-album asked for an album but no run could be recorded "
                "(no cut retained), so the album could not be created and its "
                "pictures were not remembered."
            )
    print_cut_ending(_attempt_dir_of(pipeline_result), run_id)
    return output_path, should_upload, album_name


def _keep_cut_as_run(
    config: Config,
    attempt: Path | None,
    *,
    memory_type: str | None,
    date_range: DateRange,
    clips_analyzed: int,
    clips_selected: int,
    target_seconds: float,
    cut_run: dict,
) -> str | None:
    """Record a cut that stopped before rendering as a run with no film yet.

    The CLI run opened before discovery is that run: it is described with the cut's scope,
    completed without an output path (a memory is made by its film, not its cut), and linked to
    the attempt the web client and `runs render` read. Without an observed run, a run of its
    own is recorded instead.
    """
    from dataclasses import replace

    from immich_memories.operations.run_index import record_cut_run, record_run_attempt
    from immich_memories.tracking.run_observations import current_tracker

    tracker = current_tracker()
    if tracker is None or tracker.current_run is None:
        if attempt is None:
            return None
        return record_cut_run(
            config,
            attempt,
            memory_type=memory_type,
            date_range=(date_range.start.date(), date_range.end.date()),
            clips_selected=clips_selected,
            target_duration_seconds=target_seconds,
            **cut_run,
        )
    tracker.db.describe_run(
        replace(
            tracker.current_run,
            memory_type=memory_type,
            memory_key=cut_run.get("memory_key"),
            memory_people=tuple(cut_run.get("people") or ()),
            person_name=cut_run.get("person_name"),
            person_names=tuple(cut_run.get("person_names") or ()),
            source=cut_run.get("source") or "manual",
            date_range_start=date_range.start.date(),
            date_range_end=date_range.end.date(),
            target_duration_seconds=round(target_seconds),
        )
    )
    tracker.complete_run(clips_analyzed=clips_analyzed, clips_selected=clips_selected)
    if attempt is not None:
        record_run_attempt(tracker.run_id, attempt, "", store=tracker.db.store)
    return tracker.run_id


def _keep_cut_titles(
    pipeline_result: Any,
    title: str | None,
    subtitle: str | None,
    source: Any,
    preset_params: dict | None,
) -> None:
    """A render made later from this cut (`runs render`, the web client) names it the same."""
    if (cut_attempt := _attempt_dir_of(pipeline_result)) is None:
        return
    from immich_memories.processing.render_inputs import write_cut_titles

    write_cut_titles(
        cut_attempt,
        title=title,
        subtitle=subtitle,
        source=source,
        preset_params=preset_params or {},
    )


@llm_metrics.counted
@timed("pipeline")
def run_pipeline_and_generate(
    *,
    assets: list,
    photo_assets: list | None = None,
    include_photos: bool = False,
    use_live_photos: bool = True,
    client: SyncImmichClient,
    config: Config,
    progress: ProgressDisplay,
    duration: float | None,
    duration_source: str | None = None,
    preset_duration: float | None = None,
    transition: str,
    music: str | None,
    music_volume: float = 0.5,
    no_music: bool = False,
    original_audio: bool = True,
    output_path: Path,
    output_resolution: str | None = None,
    output_orientation: str | None = None,
    scale_mode: str | None = None,
    output_format: str | None = None,
    add_date_overlay: bool = False,
    add_place_overlay: bool = False,
    debug_preserve_intermediates: bool = False,
    privacy_mode: bool = False,
    title_override: str | None = None,
    subtitle_override: str | None = None,
    llm_title: bool | None = None,
    memory_type: str | None,
    person_names: list[str],
    date_range: DateRange,
    date_ranges: tuple[DateRange, ...] | list[DateRange] | None = None,
    upload_to_immich: bool | None,
    album: str | None,
    memory_preset_params: dict | None = None,
    source: str = "manual",
    memory_key: str | None = None,
    memory_category: str | None = None,
    automation_attempt_id: str | None = None,
    dry_run: bool = False,
    no_render: bool = False,
    create_album: bool = False,
    accept_any_provenance: bool = False,
    owner_required_asset_ids: tuple[str, ...] = (),
    owner_excluded_asset_ids: tuple[str, ...] = (),
) -> tuple[Path, bool, str | None]:
    """Run smart pipeline analysis + video generation.

    Returns (result_path, should_upload, album_name).
    """
    from immich_memories.tracking.report_context import record_assets

    record_assets([*assets, *(photo_assets or [])])
    log_daily_update_notice(config)
    from immich_memories.analysis.runtime.composition import build_smart_pipeline
    from immich_memories.analysis.runtime.smart_pipeline import PipelineConfig
    from immich_memories.cache.thumbnail_cache import ThumbnailCache
    from immich_memories.generate import GenerationParams, generate_memory
    from immich_memories.generate_clips import assets_to_clips
    from immich_memories.operations.phases import OperationalPhase
    from immich_memories.tracking.models import normalize_memory_people

    assets, photo_assets = narrow_to_special_event(
        memory_type=memory_type,
        assets=assets,
        photo_assets=photo_assets,
        memory_preset_params=memory_preset_params,
    )

    resolved = ResolvedRunInputs.from_arguments(
        include_photos=include_photos,
        photo_assets=photo_assets,
        dry_run=dry_run,
        automation_attempt_id=automation_attempt_id,
        upload_to_immich=upload_to_immich,
        config=config,
        person_names=person_names,
        music=music,
        memory_preset_params=memory_preset_params,
    )

    clips = assets_to_clips(assets, min_duration=0.0)
    source_photos = resolved.photo_assets or []
    source_count = len(clips) + len(source_photos)
    if not source_count:
        print_error("No usable content (no video clips or photos)")
        sys.exit(1)

    duration_decision, stand_ins = sized_film(
        duration,
        requested_source=duration_source,
        preset_duration=preset_duration,
        memory_type=memory_type,
        clips=clips,
        photos=resolved.photo_assets,
        config=config,
        span=date_range,
        windows=date_ranges,
        accept_any_provenance=accept_any_provenance,
        checks=partial(copy_checks, client, config),
    )
    duration = duration_decision.seconds
    print_info(duration_decision.sentence())

    import logging
    import time as _time

    _runner_logger = logging.getLogger(__name__)

    print_success(f"{len(clips)} video clips and {len(source_photos)} photos ready for selection")

    # Preparation supplies measured counts; later assembly callbacks also include
    # unmeasured audio/mux waits and must not extrapolate a whole-film percentage.
    task = progress.add_task("Analyzing clips...", total=None)
    _pipeline_start = _time.monotonic()
    phases = AttemptPhaseReporter(
        config,
        resolved.attempt_id,
        progress,
        task,
    )
    phases.heartbeat.start()
    phases.emit(OperationalPhase.DISCOVERY, source_count, source_count, "Discovery complete")
    phases.emit(OperationalPhase.DOWNLOAD, 0, source_count, "Preparing source downloads")

    pipeline_config = PipelineConfig(hdr_only=False)
    output_canvas = _configure_output_canvas(
        clips=clips,
        photo_assets=resolved.photo_assets,
        config=config,
        output_resolution=output_resolution,
        output_orientation=output_orientation,
    )
    timeline_plan, planning_titles = configure_timeline(
        clips=clips,
        photo_assets=photo_assets,
        output_path=output_path,
        config=config,
        memory_type=memory_type,
        person_names=person_names,
        date_range=date_range,
        memory_preset_params=memory_preset_params,
        duration=duration,
        transition=transition,
    )
    logger.info(
        "Selection timeline: %.1fs content + %.1fs titles - %.1fs transition overlap = %.1fs target",
        timeline_plan.content_budget,
        timeline_plan.title_budget,
        timeline_plan.transition_budget,
        timeline_plan.target_duration,
    )

    # Pictures an earlier `--create-album` run picked: never the same pictures twice.
    owner_excluded_asset_ids = _merge_stored_album_exclusions(config, owner_excluded_asset_ids)

    editorial_context = build_editorial_context(
        resolved=resolved,
        config=config,
        memory_type=memory_type,
        memory_key=memory_key,
        output_stem=output_path.stem,
        assets=assets,
        date_range=date_range,
        date_ranges=date_ranges,
        duration=duration,
        duration_source=duration_decision.source,
        transition=transition,
        title_override=title_override,
        person_names=person_names,
        accept_any_provenance=accept_any_provenance,
        owner_required_asset_ids=owner_required_asset_ids,
        owner_excluded_asset_ids=owner_excluded_asset_ids,
        forwarded_stand_ins=tuple(sorted(stand_ins.ids)),
    )
    if dry_run:
        from immich_memories.cli._generation_preview import print_dry_run_preparation

        return print_dry_run_preparation(
            context=editorial_context,
            assets=assets,
            photos=(resolved.photo_assets or []) if include_photos else [],
            output_canvas=output_canvas,
            output_path=output_path,
            config=config,
            music=music,
            no_music=no_music,
            should_upload=resolved.should_upload,
            album_name=album or config.upload.album_name,
            canvas_provisional=output_orientation in {None, "auto"},
        )

    thumbnail_cache = ThumbnailCache(
        cache_dir=config.cache.cache_path / "thumbnails",
        max_size_mb=config.cache.thumbnail_cache_max_size_mb,
    )
    thumbnail_cache.begin_run()
    source_pool = resolve_editorial_pool(
        client=client, config=config, context=editorial_context, selected=[*clips, *source_photos]
    )
    pipeline = build_smart_pipeline(
        client=client,
        thumbnail_cache=thumbnail_cache,
        config=pipeline_config,
        app_config=config,
        editorial_context=editorial_context,
        source_pool=source_pool,
        dry_run=False,
    )

    phases.emit(
        OperationalPhase.SELECTION,
        0,
        source_count,
        "Preparing canonical editorial evidence",
    )
    all_candidates, pipeline_result = pipeline.run_editorial_source(
        list(source_pool.selectable),
        progress_callback=SourceProgressReporter(
            progress,
            task,
            on_phase=lambda current, total, message: phases.emit(
                OperationalPhase.SELECTION, current, total, message
            ),
            on_activity=lambda current, total, message: phases.heartbeat.note(
                OperationalPhase.SELECTION, current, total, message
            ),
        ),
        include_live_photos=use_live_photos and config.analysis.include_live_photos,
    )
    _analysis_time = _time.monotonic() - _pipeline_start
    selected_clips = pipeline_result.selected_clips
    clip_segments = pipeline_result.clip_segments

    if not selected_clips:
        # Pictures that were read and judged not worth a film are an answer, not a
        # failure; an empty pool is still an error (a filter or connection gone wrong).
        if all_candidates:
            print_info(
                nothing_worth_a_film_message(date_range, pipeline_result.stats), soft_wrap=True
            )
            end_run_without_a_film()
            sys.exit(0)
        print_error("Pipeline selected no clips")
        sys.exit(1)

    if output_orientation in {None, "auto"}:
        output_canvas = _configure_output_canvas(
            clips=selected_clips,
            photo_assets=None,
            config=config,
            output_resolution=output_resolution,
            output_orientation=output_orientation,
        )

    timing_binding = pipeline_result.stats.get("editorial_render_timing")
    timeline_plan = final_timeline(
        timeline_plan,
        timing_binding=timing_binding,
        selected_clips=selected_clips,
        clip_segments=clip_segments,
        planning_titles=planning_titles,
        memory_type=memory_type,
        transition=transition,
        config=config,
    )

    output_path = name_after_recipe(
        output_path,
        selected_clips=selected_clips,
        clip_segments=clip_segments,
        editorial_selections=pipeline_result.editorial_selections,
        memory_type=memory_type,
        date_range=date_range,
        target_duration=timeline_plan.target_duration,
    )

    print_success(f"Selected {len(selected_clips)} clips for final video")
    duration_realization = pipeline_result.stats.get("editorial_duration_realization")
    if duration_warning := editorial_duration_warning(duration_realization):
        print_warning(worded_for(config, duration_warning))

    should_upload = resolved.should_upload
    album_name = album or config.upload.album_name
    person_name = resolved.person_name

    from immich_memories.titles.film_stories import read_film_stories
    from immich_memories.titles.film_subtitle import subtitle_reader
    from immich_memories.titles.film_title import resolve_film_title

    def album_of_the_cut() -> str | None:
        from immich_memories.api.album_service import FilmScope

        pool = len(assets) + len(photo_assets or [])
        return client.album_holding_most(
            [asset.id for clip in selected_clips if (asset := getattr(clip, "asset", None))],
            scope=FilmScope(start=date_range.start, end=date_range.end, pool=pool),
        )

    resolved_title, resolved_subtitle, title_source = resolve_film_title(
        enabled=llm_title,
        title_override=title_override,
        subtitle_override=subtitle_override,
        clips=selected_clips,
        config=config,
        memory_type=memory_type,
        date_range=date_range,
        person_names=person_names,
        memory_preset_params=resolved.preset_params,
        album_lookup=album_of_the_cut,
        stories=read_film_stories(_attempt_dir_of(pipeline_result)),
        subtitle_reader=subtitle_reader(config, _attempt_dir_of(pipeline_result)),
    )
    _keep_cut_titles(
        pipeline_result, resolved_title, resolved_subtitle, title_source, resolved.preset_params
    )

    if _stops_before_rendering(dry_run=dry_run, no_render=no_render):
        return _finish_without_rendering(
            pipeline_result=pipeline_result,
            timeline_plan=timeline_plan,
            assets=assets,
            photo_assets=photo_assets,
            config=config,
            output_canvas=output_canvas,
            output_path=output_path,
            memory_type=memory_type,
            date_range=date_range,
            should_upload=should_upload,
            album_name=album_name,
            music=music,
            no_music=no_music,
            progress=progress,
            task=task,
            title=resolved_title,
            subtitle=resolved_subtitle,
            cut_run={
                "memory_key": memory_key,
                "people": normalize_memory_people(person_names),
                "person_name": person_name,
                "person_names": tuple(person_names),
                "source": source,
            },
            preset_params=resolved.preset_params,
            create_album=create_album,
            album_client=client,
        )

    progress.reset(task, total=None)

    def gen_progress(phase: str, frac: float, msg: str) -> None:
        msg = stage_text(msg)
        phases.heartbeat.activity(msg)
        from immich_memories.tracking.timing import active

        collected = active()
        estimate = collected.diagnostics.get("progress", {}) if collected else {}
        progress.update(task, description=msg, forecast=estimate.get("forecast"))

    def generation_phase(event) -> None:
        phases.heartbeat.note(event.phase, event.current, event.total, event.message)
        progress.update(task, description=event.message)

    # WHY: Photos are now in selected_clips as IMAGE-type assets.
    # generate.py's extract_clips will detect IMAGE type and render them.
    # Setting include_photos=False prevents the old _add_photos_if_enabled path.
    gen_params = GenerationParams(
        clips=selected_clips,
        output_path=output_path,
        config=config,
        client=client,
        transition=transition,
        transition_duration=config.defaults.transition_duration,
        output_resolution=output_resolution,
        output_orientation=output_orientation,
        output_canvas=output_canvas,
        scale_mode=scale_mode,
        output_format=output_format,
        add_date_overlay=add_date_overlay,
        add_place_overlay=add_place_overlay,
        debug_preserve_intermediates=debug_preserve_intermediates,
        privacy_mode=privacy_mode,
        title=resolved_title,
        subtitle=resolved_subtitle,
        title_source=title_source,
        music_path=resolved.music_path,
        music_volume=music_volume,
        no_music=no_music,
        original_audio=original_audio,
        upload_enabled=should_upload,
        upload_album=album_name,
        clip_segments=clip_segments,
        editorial_selections=pipeline_result.editorial_selections,
        memory_type=memory_type,
        person_name=person_name,
        person_names=tuple(person_names),
        date_start=date_range.start,
        date_end=date_range.end,
        source=source,
        memory_key_override=memory_key,
        memory_category=memory_category,
        memory_people=normalize_memory_people(person_names),
        automation_attempt_id=automation_attempt_id,
        include_photos=False,
        photo_assets=None,
        target_duration_seconds=duration,
        timeline_plan=timeline_plan,
        editorial_render_timing=timing_binding,
        editorial_duration_realization=duration_realization,
        editorial_attempt_dir=_attempt_dir_of(pipeline_result),
        progress_callback=gen_progress,
        phase_callback=generation_phase,
        completed_operational_phase=OperationalPhase.SELECTION,
        memory_preset_params=resolved.preset_params,
    )

    try:
        result_path = generate_memory(gen_params)
    finally:
        phases.heartbeat.stop()
    _total_time = _time.monotonic() - _pipeline_start
    _gen_time = _total_time - _analysis_time
    progress.reset(task, total=100)
    progress.update(task, completed=100)

    logger.info(
        "Full pipeline timing (%d clips, %.1fs total): "
        "analysis=%.1fs (%.0f%%), generation=%.1fs (%.0f%%)",
        len(selected_clips),
        _total_time,
        _analysis_time,
        _analysis_time / _total_time * 100 if _total_time > 0 else 0,
        _gen_time,
        _gen_time / _total_time * 100 if _total_time > 0 else 0,
    )

    # The live area is done: stop it before the block prints, or its redraw tears
    # the summary into fragments and repeats the last task line (#846).
    progress.stop()
    attempt_dir = _attempt_dir_of(pipeline_result)
    if attempt_dir is not None:
        write_llm_usage(attempt_dir, llm_metrics.active())
    console.print(
        render_run_summary(
            total_seconds=_total_time,
            analysis_seconds=_analysis_time,
            generation_seconds=_gen_time,
            eligible=len(all_candidates),
            planned=len(selected_clips),
            counters=llm_metrics.active(),
            preparation_tier=config.editorial.preparation.tier,
            storyboard=read_storyboard(attempt_dir) if attempt_dir else None,
            run_id=run_id_for_attempt(attempt_dir) if attempt_dir else None,
            review_before_sharing=review_count(attempt_dir),
        ),
        highlight=False,
        soft_wrap=True,
    )

    _send_notification(
        config,
        memory_type,
        "completed",
        _total_time,
        str(result_path),
        attempt_dir=attempt_dir,
    )

    return result_path, should_upload, album_name


def _attempt_dir_of(pipeline_result: Any) -> Path | None:
    recorded = pipeline_result.stats.get("editorial_attempt_directory")
    return Path(recorded) if recorded else None


def _send_notification(
    config: Config,
    memory_type: str | None,
    status: str,
    duration: float,
    output_path: str | None = None,
    error: str | None = None,
    warnings: list[str] | None = None,
    attempt_dir: Path | None = None,
) -> None:
    """Send notification if configured (best-effort, never raises)."""
    notif = config.notifications
    if not notif.enabled or not notif.urls:
        return
    if (status == "completed" and not notif.on_success) or (
        status == "failed" and not notif.on_failure
    ):
        return
    try:
        from immich_memories.automation.notifications import (
            notification_store,
            notify_job_complete,
            run_completion_details,
            run_film_title,
        )
        from immich_memories.i18n import resolve_film_locale

        run_warnings, asset_url = run_completion_details(config, attempt_dir)
        notify_job_complete(
            memory_type=memory_type or "unknown",
            status=status,
            duration_seconds=duration,
            output_path=output_path,
            error=error,
            warnings=[*(warnings or []), *run_warnings],
            immich_asset_url=asset_url,
            film_title=run_film_title(config, attempt_dir) if status == "completed" else None,
            locale=resolve_film_locale(config.title_screens.locale),
            urls=notif.urls,
            store=notification_store(config),
            attach_thumbnail=notif.attach_thumbnail,
            cooldown_hours=notif.cooldown_hours,
        )
    except (OSError, RuntimeError):
        logging.getLogger(__name__).debug("Notification failed", exc_info=True)
