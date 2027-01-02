"""Translate the final selected cut into the worker's path-free render envelope."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from immich_memories.api.models import AssetType
from immich_memories.config.unsupported import say_once
from immich_memories.generate_canvas import resolve_generation_canvas
from immich_memories.i18n import resolve_film_locale
from immich_memories.processing.editorial_timing import (
    bind_editorial_timeline,
    prepare_certified_timeline,
    read_editorial_timeline,
    timing_policy_for_params,
)
from immich_memories.processing.remote_render_effects import effects_for_worker
from immich_memories.processing.render_worker_abilities import SONG_CUES_CONTRACT, WorkerAbilities
from immich_memories.processing.screen_fill import FILLED

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams

# What the app and a worker must agree on beyond the app version (nightlies share one).
# v2: the Clip plan contract swapped audio_categories for has_music (#1951).
# v3: the plan carries the film's place texts; the worker names none itself (#3245).
# v4: beside the song's beats, the plan carries its bar lines, its peak and the clip that opens
# the film's biggest moment (#3136). A worker whose `/health` names the effects it draws also gets
# the film's plan of them, with everything it needs to draw it (`remote_render_effects`).
RENDER_CONTRACT_VERSION = 4
# The oldest contract a worker can speak and still get a film, one without effects.
OLDEST_CONTRACT_VERSION = 3


def build_render_request(
    params: GenerationParams, able: WorkerAbilities | None = None
) -> dict[str, Any]:
    """Freeze the kept intervals without running selection or reading any media.

    `able` is what the worker said it can do. Without it, or for one that draws no effects, the
    request is the one an app without effects sends.
    """
    from immich_memories.generate import build_memory_key
    from immich_memories.processing.encoding_plan import resolve_output_selection
    from immich_memories.processing.remote_render_access import render_access

    output = resolve_output_selection(
        config_codec=params.config.output.codec,
        config_container=params.config.output.format,
        format_override=params.output_format,
    )
    if output.container != "mp4":
        raise ValueError("Render workers support H.264 or H.265 MP4; use local rendering for MOV")
    able = able or WorkerAbilities()
    params, cut = planned_cut(params)
    effects = effects_for_worker(params, cut, able)
    if effects is None and params.map_seconds:
        cut = cut | {"timing": _without_maps(params, cut["timing"])}
    clips, binding = cut["plan"]["clips"], cut["timing"]
    canvas = resolve_generation_canvas(params)
    slots = cut["plan"].get("shared_slots", [])
    # The worker never resolves "auto" itself, so the host's language is
    # decided here, before the plan leaves this process.
    titles = params.config.title_screens.model_dump() | {
        "locale": resolve_film_locale(params.config.title_screens.locale),
    }
    look = params.scale_mode or params.config.defaults.scale_mode
    network: dict[str, Any] = {"map_tiles": params.config.network.map_tiles}
    if effects is None:
        # A worker of an older version knows only colours.
        titles["fade_color"] = params.config.title_screens.plain_fade_color
        look = _worker_look(look)
    elif effects["routes"] is not None:
        network["overpass_url"] = params.config.network.overpass_url
        network["overpass_fallback_url"] = params.config.network.overpass_fallback_url
    request = {
        "version": 1,
        "render_attempt": str(uuid4()),
        "memory_key": build_memory_key(params) or binding["sha256"],
        **render_access(params, clips, effects["pictures"] if effects else ()),
        "plan": cut["plan"]
        | {"beats": list(params.beat_times), "beat_period": params.beat_period}
        | {"song_cues": _song_cues(params)},
        "places": _places_request(params, cut, slots),
        "memory": {
            "memory_type": params.memory_type,
            "target_duration_seconds": params.target_duration_seconds,
            "date_start": _calendar_date(params.date_start),
            "date_end": _calendar_date(params.date_end),
            "person_name": params.person_name,
            # Every person a film of several people is about; the worker frames them all.
            "memory_people": list(params.memory_people),
            "preset_params": _preset_request(params.memory_preset_params),
        },
        "titles": titles | {"title": params.title or "", "subtitle": params.subtitle or ""},
        # Map tiles only: the names above are resolved, so no geocoder travels.
        "network": network,
        "timing": binding,
        "certified_content_intervals": {
            clip["asset_id"]: clip["live"]["selected_interval"]
            for clip in clips
            if clip["live"] is not None
        },
        "output": {
            "codec": output.codec.value,
            "resolution": {720: "720p", 1080: "1080p", 2160: "4k"}[
                min(canvas.width, canvas.height)
            ],
            "orientation": canvas.orientation,
            "crf": params.output_crf
            if params.output_crf is not None
            else params.config.output.effective_crf,
            "hdr_mode": params.config.output.hdr_mode.value,
            "codec_policy": params.config.output.codec_policy,
            "quality": params.config.output.quality,
        },
        "options": {
            "scale_mode": look,
            "add_date_overlay": params.add_date_overlay,
            "add_place_overlay": params.add_place_overlay,
            "privacy_mode": params.privacy_mode,
            "photo_duration": params.config.photos.duration,
            "homebase_latitude": params.config.trips.homebase_latitude,
            "homebase_longitude": params.config.trips.homebase_longitude,
        },
    }
    if effects is not None:
        request["effects"] = effects
        request["memory"]["map_seconds"] = params.map_seconds
    return request if able.contract >= SONG_CUES_CONTRACT else _for_contract_3(request)


def _for_contract_3(request: dict[str, Any]) -> dict[str, Any]:
    """The request without what contract 4 added. It knows no song's bar lines, which only cost
    some cuts their best beat, and can't be told to silence a clip."""
    clips = [dict(clip) for clip in request["plan"]["clips"]]
    if any(clip.pop("sound_off") for clip in clips):
        raise ValueError(
            "This film has a video that plays without its own sound, which the render worker is "
            "too old for: update the render worker"
        )
    plan = {key: value for key, value in request["plan"].items() if key != "song_cues"}
    return request | {"plan": plan | {"clips": clips}}


def _without_maps(params: GenerationParams, binding: dict[str, Any]) -> dict[str, Any]:
    """The cut's timing without the seconds of the route maps, which this film doesn't show."""
    timeline = replace(read_editorial_timeline(binding), map_seconds=0.0)
    policy = timing_policy_for_params(replace(params, map_seconds=0.0))
    return bind_editorial_timeline(policy, timeline, binding["source_ids"])


def _worker_look(look: str) -> str:
    """The look a worker without effects is asked for: it can't search photos for people, so it
    crops by the faces Immich knows."""
    if look != FILLED:
        return look
    say_once(
        "This render worker doesn't draw `scale_mode: %s`; photos are cropped as with `crop`",
        FILLED,
        level=logging.INFO,
    )
    return "crop"


def planned_cut(params: GenerationParams) -> tuple[GenerationParams, dict]:
    """The cut's clips and frozen timing as a worker reads them, without reading any media.

    Enough to lay the film out before it is drawn, for its music (#2473).
    """
    from immich_memories.generate_clips import validated_render_directives

    prepare_certified_timeline(params)
    directives = validated_render_directives(params)
    clips = [_clip_request(clip, params, directives.get(clip.asset.id)) for clip in params.clips]
    params, binding = _timing_binding(params, clips)
    return params, {
        "plan": {
            "clips": clips,
            "transition": params.transition,
            "transition_duration": params.transition_duration,
        }
        | _shared_slots(params),
        "timing": binding,
    }


def _song_cues(params: GenerationParams) -> dict:
    cues = params.song_cues
    return {
        "bars": list(cues.bars),
        "peak": cues.peak,
        "moment": cues.moment,
        "chapters": [list(chapter) for chapter in cues.chapters],
        "quiet": [list(stretch) for stretch in cues.quiet],
        "chorus": [list(stretch) for stretch in cues.chorus],
    }


def _shared_slots(params: GenerationParams) -> dict:
    """The neighbours that share a slot (#2468), decided here so the worker renders the same film."""
    from immich_memories.generate_shot_layout import shot_layout

    layout = params.shot_layout or shot_layout(params)
    if not layout.slots:
        return {}
    return {"shared_slots": [list(slot.asset_ids) for slot in layout.slots]}


def _places_request(params: GenerationParams, cut: dict, slots) -> dict:
    """The place texts of the film (#3245), named here so the worker draws the same ones."""
    from immich_memories.generate_film_places import resolve_film_places

    places = resolve_film_places(params, cut, slots)
    return {
        "shots": {
            asset_id: {"name": place.name, "caption": place.caption}
            for asset_id, place in places.shots.items()
        },
        "trip_stops": None
        if places.trip_stops is None
        else [{"lat": lat, "lon": lon, "name": name} for lat, lon, name in places.trip_stops],
    }


def _calendar_date(value: date | None) -> str | None:
    """The wire contract carries calendar days, including datetime-based presets."""
    if value is None:
        return None
    return (value.date() if isinstance(value, datetime) else value).isoformat()


def _preset_request(preset_params: dict) -> dict:
    """The preset parameters as JSON the worker reads back with their dates intact.

    Trip bounds are calendar days on the wire, as the top-level bounds are. Every other
    date or instant (a special day, its window and its run) is tagged, so the worker gets
    the same values the film was cut with instead of a request `json` refuses to encode.
    """
    from immich_memories.processing.dated_values import encode_dated

    result = preset_params.copy()
    for key in ("trip_start", "trip_end"):
        if isinstance(result.get(key), date):
            result[key] = _calendar_date(result[key])
    return encode_dated(result)


def _live_certificate(clip, mode: str, start: float, end: float) -> dict | None:
    if clip.editorial_live_manifest is not None:
        return clip.editorial_live_manifest
    if mode != "motion" or clip.asset.type != AssetType.IMAGE:
        return None
    from immich_memories.processing.editorial_live_render import (
        RENDER_VERSION,
        validate_editorial_live_clip,
    )

    certificate = {
        "version": RENDER_VERSION,
        "material": clip.live_burst_material,
        "selected_interval": [start, end],
    }
    validate_editorial_live_clip(clip.model_copy(update={"editorial_live_manifest": certificate}))
    return certificate


def _clip_request(clip, params, directive) -> dict:
    still = clip.asset.type == AssetType.IMAGE and not clip.live_burst_video_ids
    duration = params.config.photos.duration if still else (clip.duration_seconds or 5.0)
    interval = (
        directive.start_time if directive and directive.start_time is not None else 0.0,
        directive.end_time if directive and directive.end_time is not None else duration,
    )
    start, end = params.clip_segments.get(clip.asset.id, interval)
    mode = (directive.render_mode if directive else None) or ("still" if still else "motion")
    return {
        "asset_id": clip.asset.id,
        "start": start,
        "end": end,
        "render_mode": mode,
        "render_frame_seconds": directive.render_frame_seconds if directive else None,
        "live": _live_certificate(clip, mode, start, end),
        "rotation_override": params.clip_rotations.get(clip.asset.id),
        "has_music": bool(directive.has_music) if directive else False,
        "sound_off": bool(directive.sound_off) if directive else False,
        # The worker lets a video's sound lead or trail its picture from the same speech (#2474).
        "speech": [list(heard) for heard in directive.speech] if directive else [],
        "llm_emotion": clip.llm_emotion,
    }


def _timing_binding(params, clips: list[dict]):
    if params.target_duration_seconds is None:
        title_config = params.config.title_screens
        overhead = (
            (
                title_config.title_duration
                + title_config.ending_duration
                + max(0, len(clips) - 1) * title_config.month_divider_duration
            )
            if title_config.enabled
            else 0.0
        )
        # An unbudgeted manual film keeps its holds and full title timings. The
        # planner reserves at most 20% for titles, so fund that reserve as well.
        params = replace(
            params,
            target_duration_seconds=max(
                sum(row["end"] - row["start"] for row in clips) + overhead,
                overhead * 5,
            ),
        )
    binding = params.editorial_render_timing
    if binding is None:
        policy = timing_policy_for_params(params)
        timeline = policy.resolve(
            [{"asset_id": row["asset_id"], "seconds": row["end"] - row["start"]} for row in clips],
            {clip.asset.id: clip for clip in params.clips},
        )
        binding = bind_editorial_timeline(
            policy, timeline, [clip.asset.id for clip in params.clips]
        )
    return params, binding
