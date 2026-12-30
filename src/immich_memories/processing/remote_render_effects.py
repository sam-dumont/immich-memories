"""What a render worker is told of a film's effects, and the check of what it made of them.

The worker draws with the app's own code. It lacks what the app knows of the film: the plan, which
pictures may be shown, who is on the photos, the way a map draws. `effects_for_worker` is all of
that, sent only to a worker that says it draws effects. `film_as_drawn` lays the film out again from
what the worker says it left out, so a film is still held to the plan shot by shot.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.dynamic.units import DynamicPlan, plan_from, plan_record
from immich_memories.api.models import AssetType
from immich_memories.config.unsupported import say_once
from immich_memories.processing.planned_clips import planned_clips
from immich_memories.processing.render_worker_abilities import WorkerAbilities
from immich_memories.processing.screen_fill import FILLED
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams
    from immich_memories.processing.assembly_config import AssemblyClip

__all__ = ["PlayedFilm", "effects_for_worker", "film_as_drawn"]

logger = logging.getLogger(__name__)

_ROUTE_MAPS = frozenset({ROUTE_TILTED, ROUTE_ABOVE})
# How far a row may be from its planned length: about two frames, as for the shots of a cut.
_SAME_SECONDS = 0.07


def effects_for_worker(
    params: GenerationParams, cut: dict[str, Any], able: WorkerAbilities
) -> dict[str, Any] | None:
    """The effects part of a render request; None for a film or a worker without any."""
    fills = (params.scale_mode or params.config.defaults.scale_mode) == FILLED
    if not able.draws_any:
        return None
    plan = _plan_to_send(params) if params.config.effects.enabled else None
    if plan is None and not fills:
        return None
    from immich_memories.generate_extra_pictures import pictures_let_through
    from immich_memories.generate_film_effects import standing_photos

    ids = {clip.asset.id for clip in params.clips}
    standing = sorted(ids & set(standing_photos(params))) if plan is not None else []
    extras = {key for unit in plan.units for key in unit.extra} if plan is not None else set()
    return {
        "settings": params.config.effects.model_dump(),
        "plan": None if plan is None else plan_record(plan),
        "standing": standing,
        "pictures": sorted(pictures_let_through(params, extras)) if extras else [],
        "heads": _heads(params, cut, standing) if fills else {},
        "captions": _captions(params, cut),
        "routes": None if plan is None else _routes(params, cut, plan),
    }


def _plan_to_send(params: GenerationParams) -> DynamicPlan | None:
    """The cut's plan with what the worker may draw. One without units is still sent: the film
    also fades another way for having a plan."""
    from immich_memories.generate_dynamic import usable_plan
    from immich_memories.generate_film_effects import plan_of

    try:
        kept, usable = plan_of(params), usable_plan(params)
    except Exception as error:  # WHY: an effect that can't be read costs only itself
        logger.warning(
            "The cut's effects could not be used; it renders without them: %s",
            type(error).__name__,
        )
        return None
    if kept is None:
        return None
    if usable is None:
        return replace(kept, units=(), passages=(), lengths={})
    units = tuple(unit for unit in usable.units if unit.effect not in _ROUTE_MAPS)
    if params.privacy_mode and len(units) < len(usable.units):
        say_once("In privacy mode a film has no route map: no route is sent to the render worker")
        return replace(usable, units=units, lengths={})
    return usable


def _heads(params: GenerationParams, cut: dict[str, Any], standing: list[str]) -> dict[str, Any]:
    """What each photo shows besides the faces Immich has, None where nobody could look."""
    from immich_memories.store.photo_heads import seen_record

    still = {row["asset_id"] for row in cut["plan"]["clips"] if row["render_mode"] == "still"}
    photos = [
        clip.asset
        for clip in params.clips
        if clip.asset.type == AssetType.IMAGE and clip.asset.id in still | set(standing)
    ]
    seen = {asset.id: params.heads.seen_on(asset, params) for asset in photos}
    return {key: None if found is None else seen_record(found) for key, found in seen.items()}


def _captions(params: GenerationParams, cut: dict[str, Any]) -> dict[str, str | None]:
    """The place captions of the film with its effects in place, by what plays."""
    if not params.add_place_overlay or params.privacy_mode:
        return {}
    from immich_memories.generate_dynamic import planned_units
    from immich_memories.generate_film_places import resolve_film_places

    laid_out = planned_units(params, cut, Path())
    places = resolve_film_places(params, laid_out, laid_out["plan"].get("shared_slots", ()))
    return {key: place.caption for key, place in places.shots.items()}


def _routes(
    params: GenerationParams, cut: dict[str, Any], plan: DynamicPlan
) -> dict[str, Any] | None:
    """The ways the film's maps draw, whole, and no other day's; none in privacy mode."""
    if params.privacy_mode:
        return None
    from immich_memories.generate_film_effects import routes_of
    from immich_memories.generate_settings import build_title_settings, recorded_way
    from immich_memories.processing.editorial_timing import read_editorial_timeline
    from immich_memories.tracks.sent_routes import sent_routes

    days = {unit.options.get("day") for unit in plan.units if unit.effect in _ROUTE_MAPS}
    try:
        timed = replace(params, timeline_plan=read_editorial_timeline(cut["timing"]))
        clips = planned_clips(params, cut["plan"]["clips"], Path())
        titles = build_title_settings(timed, timed.config, clips)
        # The maps of a trip show all that was recorded of it.
        whole = titles is not None and recorded_way(timed, titles) is not None
        if not whole and not days:
            return None
        sent = sent_routes(routes_of(params), lambda day: whole or day.day.isoformat() in days)
    except Exception as error:  # WHY: a map is an extra, and the error could hold a place
        logger.warning("The film's routes could not be sent: %s", type(error).__name__)
        return None
    if sent is not None:
        logger.info("The way of %d days goes to the render worker for its maps", len(sent["days"]))
    return sent


@dataclass(frozen=True, slots=True)
class PlayedFilm:
    """The film a worker says it made: its clips as the app lays them out, over the cut with its
    effects in place, and what isn't in it."""

    clips: tuple[AssemblyClip, ...]
    cut: dict[str, Any]
    left_out: tuple[str, ...] = ()


def film_as_drawn(
    params: GenerationParams,
    request: dict[str, Any],
    status: Mapping[str, Any],
    shots: tuple[AssemblyClip, ...],
    directory: Path,
) -> PlayedFilm | None:
    """The film the worker's report describes, laid out here; None for one without effects.

    `shots` are the cut's, as the worker prepared them. Raises `ValueError` when what it says it
    played isn't that film, row by row.
    """
    report, sent = status.get("effects"), (request.get("effects") or {}).get("plan")
    if sent is None or not sent["units"]:
        return None
    if report is None:
        raise ValueError("The render worker doesn't say what it made of the film's effects")
    from immich_memories.generate_dynamic import cut_as_drawn
    from immich_memories.generate_film_effects import DrawnEffects

    drawn = DrawnEffects.told(report, plan_from(sent), shots)
    asked = {"plan": request["plan"], "timing": request["timing"]}
    cut = cut_as_drawn(params, drawn, asked, directory)
    rows = [(row["asset_id"], row["end"] - row["start"]) for row in cut["plan"]["clips"]]
    played = [(str(key), float(seconds)) for key, seconds in report["film"]]
    if [key for key, _ in played] != [key for key, _ in rows]:
        raise ValueError("The render worker changed what the film's effects show")
    for (_, seconds), (_, planned) in zip(played, rows, strict=True):
        if not math.isclose(seconds, planned, abs_tol=_SAME_SECONDS):
            raise ValueError("The render worker changed how long the film's effects last")
    prepared = {shot.asset_id: shot for shot in shots}
    clips = tuple(
        _placed_like(clip, prepared[row.get("dated_like") or row.get("near", row["asset_id"])])
        for clip, row in zip(
            planned_clips(params, cut["plan"]["clips"], directory),
            cut["plan"]["clips"],
            strict=True,
        )
    )
    return PlayedFilm(clips, cut, drawn.left_out)


def _placed_like(clip: AssemblyClip, shot: AssemblyClip) -> AssemblyClip:
    """The clip where the film has it: a film in privacy mode is somewhere else than its cut."""
    return replace(
        clip,
        date=shot.date,
        captured_at=shot.captured_at,
        latitude=shot.latitude,
        longitude=shot.longitude,
        location_name=shot.location_name,
    )
