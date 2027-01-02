"""Clip extraction, probing, and cleanup for generate pipeline."""

from __future__ import annotations

import contextlib
import logging
import subprocess
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.generate_downloads import preparation_route
from immich_memories.generate_privacy import clip_location_name
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.preparation_fallbacks import note_fallback
from immich_memories.processing.render_control import check_render_stopped
from immich_memories.progress_text import Stage, coded
from immich_memories.shot_lengths import MIN_MOTION_SECONDS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from immich_memories.analysis.runtime.plan import EditorialSelection
    from immich_memories.api.outage import OutageWatch
    from immich_memories.cache.prepared_source_bank import PreparedSourceBank
    from immich_memories.cache.video_cache import CacheBatch
    from immich_memories.config.loader import Config
    from immich_memories.generate import GenerationParams
    from immich_memories.processing.download_coordinator import (
        DownloadCoordinator,
        DownloadResult,
        PrefetchAsset,
    )
    from immich_memories.processing.probe_cache import ProbeCache

logger = logging.getLogger(__name__)


def _reject(message: str, offenders: Iterable[str]) -> None:
    named = sorted(offenders)
    if named:
        raise ValueError(message + ", ".join(named))


def _impossible_motion(directive: EditorialSelection, clip) -> bool:
    from immich_memories.api.models import AssetType

    return (
        directive.render_mode == "motion"
        and clip.asset.type == AssetType.IMAGE
        and not (
            clip.live_burst_video_ids
            and clip.live_burst_trim_points
            and len(clip.live_burst_video_ids or ()) == len(clip.live_burst_trim_points or ())
        )
    )


def _video_still(directive: EditorialSelection, clip) -> bool:
    from immich_memories.api.models import AssetType

    return directive.render_mode == "still" and clip.asset.type == AssetType.VIDEO


def _frame_outside_source(directive: EditorialSelection, clip) -> bool:
    return _video_still(directive, clip) and (
        directive.render_frame_seconds is not None
        and (clip.duration_seconds <= 0 or directive.render_frame_seconds >= clip.duration_seconds)
    )


def _validate_certified_directive(
    params: GenerationParams, clip, directives: tuple[EditorialSelection, ...]
) -> None:
    from immich_memories.processing.editorial_live_render import validate_editorial_live_clip

    validate_editorial_live_clip(clip)
    directive = next((row for row in directives if row.asset_id == clip.asset.id), None)
    interval = tuple(clip.editorial_live_manifest["selected_interval"])
    if (
        directive is None
        or directive.render_mode != "motion"
        or (directive.start_time, directive.end_time) != interval
    ):
        raise ValueError("Editorial Live directive changed its certified interval")
    declared = getattr(params, "clip_segments", {}).get(clip.asset.id)
    if declared is not None and tuple(declared) != interval:
        raise ValueError("Editorial Live segment overrides its certified interval")


def validated_render_directives(params: GenerationParams) -> dict[str, EditorialSelection]:
    """Validate the run-level rendering contract before any source work starts."""
    from collections import Counter

    directives = tuple(getattr(params, "editorial_selections", ()))
    ids = tuple(directive.asset_id for directive in directives)
    _reject(
        "duplicate render directives: ",
        (asset_id for asset_id, count in Counter(ids).items() if count > 1),
    )
    clips_by_id = {clip.asset.id: clip for clip in params.clips}
    _reject("unknown render directive asset IDs: ", set(ids) - set(clips_by_id))
    _reject(
        "IMAGE motion directive needs a Live Photo family: ",
        (
            directive.asset_id
            for directive in directives
            if _impossible_motion(directive, clips_by_id[directive.asset_id])
        ),
    )
    _reject(
        "video still rendering needs an exact frame timestamp: ",
        (
            directive.asset_id
            for directive in directives
            if _video_still(directive, clips_by_id[directive.asset_id])
            and directive.render_frame_seconds is None
        ),
    )
    _reject(
        "frame timestamp outside source duration: ",
        (
            directive.asset_id
            for directive in directives
            if _frame_outside_source(directive, clips_by_id[directive.asset_id])
        ),
    )
    for clip in params.clips:
        if clip.editorial_live_manifest is not None:
            _validate_certified_directive(params, clip, directives)
    return {directive.asset_id: directive for directive in directives}


def probe_file_duration(path: Path, *, probe_cache: ProbeCache | None = None) -> float | None:
    """Probe actual file duration via ffprobe. Returns None on failure."""
    from immich_memories.processing.probe_cache import ProbeCache, ProbeError

    with contextlib.suppress(OSError, ProbeError, ValueError):
        duration = (probe_cache or ProbeCache()).get(path).duration_seconds
        return duration or None
    return None


def _prefetch_assets(
    clips: list,
    directives: dict[str, EditorialSelection] | None = None,
    config: Config | None = None,
) -> list[PrefetchAsset]:
    """Return network-only video targets, including burst components."""
    from immich_memories.processing.download_coordinator import DownloadTarget

    targets: list[PrefetchAsset] = []
    decisions = directives or {}
    for clip in clips:
        if (
            clip.editorial_live_manifest is None
            and clip.local_path
            and Path(clip.local_path).exists()
        ):
            continue
        if preparation_route(clip, decisions.get(clip.asset.id), config) == "photo":
            continue
        if clip.live_burst_video_ids and clip.live_burst_trim_points:
            targets.extend(DownloadTarget(id=video_id) for video_id in clip.live_burst_video_ids)
        else:
            targets.append(clip.asset)
    return targets


def _download_video_path(
    params: GenerationParams,
    clip,
    video_cache: CacheBatch | None,
    output_dir: Path,
    prefetched: dict[str, DownloadResult] | None,
) -> Path | None:
    """Resolve one clip's source without retrying completed burst prefetches."""
    from immich_memories.generate_downloads import download_clip

    if clip.live_burst_video_ids and clip.live_burst_trim_points:
        burst_results = (
            {
                video_id: prefetched[video_id]
                for video_id in clip.live_burst_video_ids
                if video_id in prefetched
            }
            if prefetched is not None
            else None
        )
        return download_clip(
            params.client,
            video_cache,
            clip,
            output_dir,
            prefetched_burst_results=burst_results,
            hardware_enabled=params.config.hardware.enabled,
            config=params.config,
        )

    prefetched_result = prefetched.get(clip.asset.id) if prefetched is not None else None
    if prefetched_result and prefetched_result.path is not None:
        return prefetched_result.path
    if prefetched_result and prefetched_result.error:
        logger.warning("Failed to prefetch %s: %s", clip.asset.id, prefetched_result.error)
        return None
    return download_clip(params.client, video_cache, clip, output_dir, config=params.config)


@dataclass(frozen=True)
class _Extraction:
    """The one run's sources, caches and progress reporting, shared by every clip."""

    params: GenerationParams
    video_cache: CacheBatch | None
    output_dir: Path
    directives: dict[str, EditorialSelection]
    prefetched: dict[str, DownloadResult] | None
    probe_cache: ProbeCache | None
    report: Callable[[str, float, str], None]
    prepared_sources: PreparedSourceBank | None = None
    # This run's own directory for cut segments (#2452); the shared one when None.
    scratch: Path | None = None


def new_run_scratch() -> Path:
    """A directory of this run's own for the segments it cuts, inside the private scratch.

    Segment names are a function of the source file and the window, so two runs cutting
    the same window of the same cached original would share one file, and the first to
    finish deleted it from under the other: a film one shot short, without a word.
    """
    import tempfile

    from immich_memories.security import private_temp_dir

    return Path(tempfile.mkdtemp(prefix="run-", dir=private_temp_dir("clips")))


def photo_hold_seconds(
    params: GenerationParams, clip, directive: EditorialSelection | None
) -> float | None:
    """How long the editor holds a still on screen; None leaves it to `photos.duration`."""
    segment = params.clip_segments.get(clip.asset.id) if directive is not None else None
    return None if segment is None else segment[1] - segment[0]


def segment_window(params: GenerationParams, clip) -> tuple[float, float]:
    """The stretch of a video the run cuts: the editor's window, else the whole clip."""
    return params.clip_segments.get(clip.asset.id, (0.0, clip.duration_seconds or 5.0))


def _rendered_photo(extraction: _Extraction, clip, directive: EditorialSelection | None):
    from immich_memories.generate_photos import render_photo_as_clip

    return render_photo_as_clip(
        clip,
        extraction.params,
        extraction.output_dir,
        duration_seconds=photo_hold_seconds(extraction.params, clip, directive),
    )


_PREPARATION_ERRORS = (OSError, subprocess.SubprocessError, RuntimeError, ValueError)


def _fallen_source(extraction: _Extraction, clip, name: str, exc: Exception):
    """What plays when a selected source cannot be prepared: its still, or nothing.

    One source is never a reason to lose the film (#2679). A Live Photo whose certified
    motion fails is still a photo, so its still holds the same slot. Anything else leaves
    the film by name, and the film is that much shorter.
    """
    from immich_memories.api.models import AssetType

    manifest = clip.editorial_live_manifest
    if manifest is not None and clip.asset.type == AssetType.IMAGE:
        from immich_memories.generate_photos import render_photo_as_clip

        start, end = manifest["selected_interval"]
        try:
            still = render_photo_as_clip(
                clip, extraction.params, extraction.output_dir, duration_seconds=end - start
            )
        except _PREPARATION_ERRORS as still_exc:
            logger.warning("%s leaves the film: %s; its still failed too: %s", name, exc, still_exc)
            return None
        if still is not None:
            logger.warning("%s plays as its still: %s", name, exc)
            return still
    logger.warning("%s leaves the film: %s", name, exc)
    return None


def _extracted_segment(extraction: _Extraction, clip, video_path: Path, progress: float, name: str):
    from immich_memories.processing.clips import extract_clip
    from immich_memories.processing.margin_sound import extract_margin_sound

    params = extraction.params
    start_time, end_time = segment_window(params, clip)

    extraction.report("extract", progress, coded(Stage.RENDER_EXTRACTING, name=name))
    if clip.editorial_live_manifest is not None:
        from immich_memories.processing.editorial_live_render import certified_live_window

        # The assembly decodes the interval from the merged file itself (#3094).
        _start, duration = certified_live_window(clip, video_path, extraction.output_dir)
        segment_path = video_path
    else:
        head = _footage_before(params, clip, start_time)
        segment_path = extract_clip(
            video_path,
            start_time=start_time - head,
            # A little footage past the window, for a join to grow into onto a beat (#2473).
            end_time=end_time + _footage_past(params, clip, end_time),
            config=params.config,
            scratch_dir=extraction.scratch,
        )
        # The sound around the window, while the source is on disk, for a J or L cut (#2474).
        extract_margin_sound(video_path, start_time, end_time, segment_path)

        # WHY: the segment plays its window. A copy starts on the window (#3153), and
        # its length runs a few frames past the request, to the packets the copy kept,
        # and past the window by the footage asked for after it. The window caps it;
        # a file shorter than the window (a damaged source) caps it lower, so a clip
        # never claims frames it does not have.
        nominal_duration = end_time - start_time
        actual_duration = (
            probe_file_duration(segment_path, probe_cache=extraction.probe_cache)
            if extraction.probe_cache is not None
            else probe_file_duration(segment_path)
        )
        if actual_duration:
            duration = min(actual_duration - head, nominal_duration)
        else:
            note_fallback("segment timed by its request: ffprobe could not measure it")
            duration = nominal_duration

    return _segment_clip(extraction, clip, segment_path, duration)


def _footage_before(params: GenerationParams, clip, start_time: float) -> float:
    """Seconds of source a segment holds before its window: with effects on, what a drawn join
    shows of a shot before its cut, so a video already moves when it comes in."""
    from immich_memories.processing.join_spares import LONGEST_LEAD_SECONDS

    if not params.config.effects.enabled:
        return 0.0
    asked = params.clip_spares.get(clip.asset.id, (0.0, 0.0))[0]
    return min(start_time, max(LONGEST_LEAD_SECONDS, asked))


def _footage_past(params: GenerationParams, clip, end_time: float) -> float:
    """Seconds of source after a window that a segment can hold: up to a beat cut's reach, and
    with effects on, up to what a drawn join shows of a shot after its cut."""
    from immich_memories.processing.beat_cuts import VIDEO_REACH_SECONDS
    from immich_memories.processing.join_spares import LONGEST_TAIL_SECONDS

    reach = VIDEO_REACH_SECONDS
    if params.config.effects.enabled:
        asked = params.clip_spares.get(clip.asset.id, (0.0, 0.0))[1]
        reach += max(LONGEST_TAIL_SECONDS, asked)
    if not clip.duration_seconds:
        return reach
    return min(reach, max(0.0, clip.duration_seconds - end_time))


def _tail_reach(extraction: _Extraction, clip, segment_path: Path, duration: float) -> float:
    """Seconds the segment's picture runs past the window it plays; none for a Live Photo."""
    if clip.editorial_live_manifest is not None:
        return 0.0
    actual = probe_file_duration(segment_path, probe_cache=extraction.probe_cache)
    # The source past the window is what the cut asked for; frames a copy carries
    # beyond its request, to finish its last packets, are not footage to reach into.
    start, end = segment_window(extraction.params, clip)
    played = _footage_before(extraction.params, clip, start) + duration
    past = _footage_past(extraction.params, clip, end)
    return min(past, max(0.0, (actual or played) - played))


def _segment_clip(extraction: _Extraction, clip, segment_path: Path, duration: float):
    """Label a prepared segment with this run's view of it: date, place, rotation, mood.

    A certified Live clip's segment is its merged material, which plays from the
    certified start.
    """
    from immich_memories.analysis.facts.framing_target import picture_faces
    from immich_memories.generate_photos import memory_subjects

    params = extraction.params
    exif = clip.asset.exif_info
    directive = extraction.directives.get(clip.asset.id)
    head = 0.0
    if clip.editorial_live_manifest is None:
        head = _footage_before(params, clip, segment_window(params, clip)[0])
    return AssemblyClip(
        path=segment_path,
        duration=duration,
        input_seek=_certified_start(clip) + head,
        head_reach=head,
        date=clip.asset.local_taken_at.strftime("%Y-%m-%d"),
        captured_at=clip.asset.local_taken_at.isoformat(),
        asset_id=clip.asset.id,
        rotation_override=params.clip_rotations.get(clip.asset.id),
        llm_emotion=clip.llm_emotion,
        latitude=exif.latitude if exif else None,
        longitude=exif.longitude if exif else None,
        location_name=clip_location_name(exif),
        has_music=bool(directive.has_music) if directive is not None else False,
        sound_off=bool(directive.sound_off) if directive is not None else False,
        known_faces=picture_faces(clip.asset, memory_subjects(params)),
        tail_reach=_tail_reach(extraction, clip, segment_path, duration),
        **_window_sound(params, clip, directive, segment_path),
    )


def _certified_start(clip) -> float:
    manifest = clip.editorial_live_manifest
    return 0.0 if manifest is None else float(manifest["selected_interval"][0])


def _window_sound(params, clip, directive, segment_path: Path) -> dict[str, Any]:
    """A video's margin sound, when it kept some, and its speech on that sound's clock."""
    from immich_memories.processing.margin_sound import margin_sound_path, margin_start

    margins = margin_sound_path(segment_path)
    if not margins.is_file():
        return {}
    zero = margin_start(segment_window(params, clip)[0])
    heard = directive.speech if directive is not None else ()
    return {
        "speech": tuple((begin - zero, end - zero) for begin, end in heard),
        "sound_margins": margins,
    }


def _rendered_clip(
    extraction: _Extraction,
    clip,
    progress: float,
    name: str,
    *,
    sources: Callable[[], dict[str, DownloadResult]] | None = None,
):
    """Reuse this source's banked preparation, or prepare it and bank the result (#2032).

    ``sources`` downloads the clip's media only when it has to be prepared: a reused
    source costs no request to Immich.
    """

    def prepare():
        resolved = extraction if sources is None else replace(extraction, prefetched=sources())
        return _prepared_clip(resolved, clip, progress, name)

    bank = extraction.prepared_sources
    if bank is None:
        return prepare()
    from immich_memories.generate_prepared_sources import PreparationRequest, reuse_or_prepare

    return reuse_or_prepare(
        bank,
        PreparationRequest(
            extraction.params,
            clip,
            extraction.directives.get(clip.asset.id),
            extraction.output_dir,
            extraction.scratch,
        ),
        prepare=prepare,
        dress=lambda path, duration: _segment_clip(extraction, clip, path, duration),
    )


def _prepared_clip(extraction: _Extraction, clip, progress: float, name: str):
    """Render one selected source as the directive demands, or report nothing usable."""
    check_render_stopped()
    params = extraction.params
    directive = extraction.directives.get(clip.asset.id)
    route = preparation_route(clip, directive, params.config)
    if route == "photo":
        return _rendered_photo(extraction, clip, directive)

    video_path = _download_video_path(
        params, clip, extraction.video_cache, extraction.output_dir, extraction.prefetched
    )
    if not video_path or not video_path.exists():
        if clip.editorial_live_manifest is not None:
            raise ValueError("Certified editorial Live source is unavailable")
        if route == "motion":
            # A burst that fell under the motion floor on the way plays its still (#2453).
            return _rendered_photo(extraction, clip, directive)
        logger.warning(f"Failed to download {clip.asset.id}, skipping")
        return None

    if route == "still":
        from immich_memories.generate_photos import render_video_frame_as_clip

        assert directive is not None and directive.render_frame_seconds is not None
        return render_video_frame_as_clip(
            clip,
            params,
            extraction.output_dir,
            video_path=video_path,
            frame_seconds=directive.render_frame_seconds,
        )

    return _extracted_segment(extraction, clip, video_path, progress, name)


def _end_waits_on_stop(watch: OutageWatch | None) -> None:
    """Free the workers waiting for Immich when the run itself is ending (Ctrl+C, a failure)."""
    import sys

    if watch is not None and sys.exc_info()[0] is not None:
        watch.abandon()


def _prepare_in_workers(
    params,
    video_cache,
    output_dir,
    directives,
    coordinator,
    report,
    prepared_sources,
    scratch,
    *,
    probe_cache: ProbeCache | None,
    counted: tuple[int, int],
):
    from immich_memories.generate_canvas import resolve_generation_canvas
    from immich_memories.generate_photos import preparation_dir
    from immich_memories.processing.memory_budget import source_prepare_workers
    from immich_memories.processing.probe_cache import ProbeCache
    from immich_memories.processing.source_preparation import prepare_sources

    canvas = resolve_generation_canvas(params)
    workers, why = source_prepare_workers(params.config.analysis.source_prepare_workers)
    logger.info("Photo preparation: %s", why)
    ordered = {}
    jobs = list(enumerate(params.clips))

    def prepare(client, job):
        index, clip = job
        # Named by the source: videos and stills are prepared in separate passes (#2475).
        work_dir = preparation_dir(output_dir, clip.asset.id)
        work_dir.mkdir(parents=True, exist_ok=True)
        worker_params = replace(params, client=client, output_canvas=canvas, progress_callback=None)
        worker_cache = ProbeCache()
        extraction = _Extraction(
            worker_params,
            video_cache,
            work_dir,
            directives,
            None,
            worker_cache,
            lambda *_args: None,
            prepared_sources,
            scratch,
        )
        name = clip.asset.original_file_name or clip.asset.id[:8]
        try:
            rendered = _rendered_clip(
                extraction,
                clip,
                0.0,
                name,
                sources=lambda: coordinator.sources_for(
                    client,
                    _prefetch_assets([clip], directives, params.config),
                ),
            )
        except _PREPARATION_ERRORS as exc:
            rendered = _fallen_source(extraction, clip, name, exc)
        entry = worker_cache.export_entry(rendered.path) if rendered and probe_cache else None
        return rendered, entry

    for completed, (index, (rendered, entry)) in enumerate(
        prepare_sources(
            jobs,
            client=coordinator.worker_client,
            prepare=prepare,
            workers=workers,
            stopping=lambda: _end_waits_on_stop(params.outage_watch),
        ),
        1,
    ):
        if rendered is not None:
            if entry is not None and probe_cache is not None:
                probe_cache.import_entry(rendered.path, entry)
            ordered[index] = rendered
        done = counted[0] + completed
        report(
            "extract",
            done / counted[1] * 0.7,
            coded(Stage.RENDER_SOURCES_PREPARED, done=done, total=counted[1]),
        )
    return sorted(ordered.items())


def extract_clips(
    params: GenerationParams,
    video_cache: CacheBatch | None,
    output_dir: Path,
    *,
    download_coordinator: DownloadCoordinator | None = None,
    probe_cache: ProbeCache | None = None,
    prepared_sources: PreparedSourceBank | None = None,
    scratch_dir: Path | None = None,
) -> list[AssemblyClip]:
    """Download videos and extract clip segments. Renders IMAGE clips as photo animations.

    With ``prepared_sources``, a source an earlier run prepared to the same recipe is
    reused instead of downloaded and prepared again. Segments are cut into
    ``scratch_dir``, the run's own directory, or a new one made for this call.
    """
    extract = partial(
        _extract_clips_into,
        params,
        video_cache,
        output_dir,
        download_coordinator=download_coordinator,
        probe_cache=probe_cache,
        prepared_sources=prepared_sources,
    )
    if scratch_dir is not None:
        return extract(scratch_dir)
    scratch = new_run_scratch()
    try:
        return extract(scratch)
    finally:
        # Kept only while it holds segments; their cleanup removes it then.
        with contextlib.suppress(OSError):
            scratch.rmdir()


def _extract_clips_into(
    params: GenerationParams,
    video_cache: CacheBatch | None,
    output_dir: Path,
    scratch: Path,
    *,
    download_coordinator: DownloadCoordinator | None,
    probe_cache: ProbeCache | None,
    prepared_sources: PreparedSourceBank | None,
) -> list[AssemblyClip]:
    """Prepare the videos, then the stills at the rate those videos give the film (#2475).

    A still animated at 30 fps in a 25 fps film loses a frame in six and jitters. Its rate
    is decided before its bank lookup, so a re-render never reuses a still made at another.
    """
    from immich_memories.generate_canvas import resolve_generation_canvas
    from immich_memories.generate_settings import still_render_transfer, warn_of_hdr_without_zscale
    from immich_memories.processing.ffmpeg_prober import film_frame_rate, probe_rate
    from immich_memories.processing.probe_cache import ProbeCache

    directives = validated_render_directives(params)
    still = [
        preparation_route(clip, directives.get(clip.asset.id), params.config) == "photo"
        for clip in params.clips
    ]
    prepare = partial(
        _prepare_part,
        video_cache=video_cache,
        output_dir=output_dir,
        scratch=scratch,
        download_coordinator=download_coordinator,
        probe_cache=probe_cache,
        prepared_sources=prepared_sources,
        directives=directives,
    )
    cache = probe_cache or ProbeCache()
    if not any(still):
        only = [clip for _position, clip in prepare(params)]
        warn_of_hdr_without_zscale(only, cache)
        return only
    # WHY (#2708): each pass copies the parameters with only its own sources. Decided
    # after the split, the canvas was voted by the stills alone (a tie falls back to
    # landscape), so a portrait still in a portrait film was fitted twice. The whole cut
    # decides it here, and both copies carry it.
    resolve_generation_canvas(params)
    moving = [i for i, is_still in enumerate(still) if not is_still]
    stills = [i for i, is_still in enumerate(still) if is_still]
    prepared: dict[int, AssemblyClip] = {}
    # One count over both passes, so the reported progress never starts over (#2694).
    overall = len(params.clips)
    moving_params = replace(params, clips=[params.clips[i] for i in moving])
    for position, clip in prepare(moving_params, counted=(0, overall)):
        prepared[moving[position]] = clip
    videos = list(prepared.values())
    warn_of_hdr_without_zscale(videos, cache)
    rate = film_frame_rate(videos, partial(probe_rate, cache))
    at_film_rate = replace(
        params,
        clips=[params.clips[i] for i in stills],
        photo_fps=rate,
        photo_transfer=still_render_transfer(params, videos, len(stills), probe_cache=cache),
    )
    for position, clip in prepare(at_film_rate, counted=(len(moving), overall)):
        prepared[stills[position]] = clip
    return [prepared[i] for i in sorted(prepared)]


def _prepare_part(
    params: GenerationParams,
    *,
    video_cache: CacheBatch | None,
    output_dir: Path,
    scratch: Path,
    download_coordinator: DownloadCoordinator | None,
    probe_cache: ProbeCache | None,
    prepared_sources: PreparedSourceBank | None,
    directives: dict[str, EditorialSelection],
    counted: tuple[int, int] | None = None,
) -> list[tuple[int, AssemblyClip]]:
    """Prepare ``params.clips``; each prepared clip with its position among them.

    ``counted`` is (sources prepared before this part, sources in the whole run), for a
    run that prepares its sources in more than one part.
    """

    def _report(phase: str, progress: float, msg: str) -> None:
        if params.progress_callback:
            params.progress_callback(phase, progress, msg)

    if not params.clips:
        return []
    assembly_clips: list[tuple[int, AssemblyClip]] = []
    before, total = counted or (0, len(params.clips))
    prefetched: dict[str, DownloadResult] | None = None
    if download_coordinator is not None:
        return _prepare_in_workers(
            params,
            video_cache,
            output_dir,
            directives,
            download_coordinator,
            _report,
            prepared_sources,
            scratch,
            probe_cache=probe_cache,
            counted=(before, total),
        )
    extraction = _Extraction(
        params,
        video_cache,
        output_dir,
        directives,
        prefetched,
        probe_cache,
        _report,
        prepared_sources,
        scratch,
    )

    for i, clip in enumerate(params.clips):
        progress = ((before + i) / total) * 0.7
        clip_name = clip.asset.original_file_name or clip.asset.id[:8]
        _report("extract", progress, coded(Stage.RENDER_DOWNLOADING, name=clip_name))

        try:
            rendered = _rendered_clip(extraction, clip, progress, clip_name)
        except _PREPARATION_ERRORS as e:
            # Only an empty cut is an error.
            rendered = _fallen_source(extraction, clip, clip_name, e)
        if rendered:
            assembly_clips.append((i, rendered))

    return assembly_clips


def _temp_clip_paths(assembly_clips: list[AssemblyClip]) -> list[Path]:
    """The segments FFmpeg cut into the private scratch dir, which outlive no run.

    Matched by that dir rather than by a "tmp" in the path: macOS's temp dir has none, so
    every cut segment leaked there, and a Linux output path holding one was fair game.
    """
    from immich_memories.security import private_temp_dir

    scratch = private_temp_dir("clips")
    # A shared slot's own shots were cut there too (#2468).
    shots = [shot for clip in assembly_clips for shot in (clip, *clip.cells, *clip.instead)]
    return [shot.path for shot in shots if shot.path.is_relative_to(scratch) and shot.path.exists()]


def _remove_emptied_run_dirs(paths: list[Path]) -> None:
    """Drop the run directories those segments lived in, once nothing else is left in them."""
    from immich_memories.security import private_temp_dir

    root = private_temp_dir("clips")
    for directory in {path.parent for path in paths}:
        if directory != root and directory.is_relative_to(root):
            with contextlib.suppress(OSError):
                directory.rmdir()


def cleanup_temp_clips(assembly_clips: list[AssemblyClip]) -> None:
    paths = _temp_clip_paths(assembly_clips)
    for path in paths:
        with contextlib.suppress(OSError):
            path.unlink()
    _remove_emptied_run_dirs(paths)


def keep_temp_clips(assembly_clips: list[AssemblyClip], keep_dir: Path) -> None:
    """Move the cut's extracted segments out of the private temp dir, beside the film.

    They are cut into a temp dir the system may clear, so `--keep-intermediates` would
    otherwise keep everything but the segments the film was assembled from (#2133).
    """
    import shutil

    paths = _temp_clip_paths(assembly_clips)
    if not paths:
        return
    keep_dir.mkdir(parents=True, exist_ok=True)
    for path in paths:
        shutil.move(path, keep_dir / path.name)
    _remove_emptied_run_dirs(paths)
    logger.info("Kept %d cut segments in %s", len(paths), keep_dir)


def cleanup_temp_dirs(output_dir: Path) -> None:
    """Remove intermediate directories created during generation."""
    import shutil

    for subdir in (
        ".title_screens",
        ".intermediates",
        ".live_merges",
        ".assembly_temps",
        ".temporary_downloads",
        ".source_preparation",
        ".music-first",
        ".on-beat",
        ".dynamic",
        "photos",
    ):
        path = output_dir / subdir
        if path.exists():
            with contextlib.suppress(Exception):
                shutil.rmtree(path)
    # The mix already carries the mastered track; the wav is a ~6 MB by-product.
    for mastered in output_dir.glob("mastered_*.wav"):
        with contextlib.suppress(OSError):
            mastered.unlink()


def assets_to_clips(assets: list, *, min_duration: float = MIN_MOTION_SECONDS) -> list:
    """Convert metadata to timed clips; a zero minimum leaves admission to the editor."""
    from immich_memories.api.models import VideoClipInfo

    clips = []
    for asset in assets:
        duration = asset.duration_seconds or 0
        if duration < min_duration:
            continue
        clips.append(
            VideoClipInfo(
                asset=asset,
                duration_seconds=duration,
                width=asset.width,
                height=asset.height,
            )
        )
    return clips
