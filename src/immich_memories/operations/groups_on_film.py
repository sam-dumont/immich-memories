"""A cut's clips laid out with the groups its film shows, for its length before it is rendered.

The render fits the plan once more (`generate_dynamic`), with what it then knows of cards and
lost pictures. Here the plan is taken at its word: every unit as long as it was planned.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from immich_memories.analysis.dynamic.passages import in_place
from immich_memories.analysis.dynamic.timing import planned_seconds
from immich_memories.analysis.dynamic.units import (
    AFTER,
    ENDING,
    JOIN,
    OPENING,
    PASSAGE,
    SHOT,
    DynamicPlan,
    Unit,
)
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.join_policy import CUT

__all__ = ["with_groups"]


def with_groups(
    clips: Sequence[AssemblyClip], plan: DynamicPlan
) -> tuple[list[AssemblyClip], dict[str, str]]:
    """The film's clips, a group as one of them under its first shot's id, and for each shot of a
    group that id. A unit of a shot the film no longer has is left out, as the render leaves it."""
    film = _with_passages(list(clips), plan)
    here = {clip.asset_id for clip in film}
    units = [unit for unit in plan.units if unit.kind != JOIN and set(unit.chosen) <= here]
    film = [replace(clip, duration=plan.lengths.get(clip.asset_id, clip.duration)) for clip in film]
    shown_by: dict[str, str] = {}
    for unit in units:
        if unit.kind == SHOT:
            film = [_as_long_as(unit, clip) for clip in film]
        elif unit.chosen:
            first, *others = unit.chosen
            seconds = planned_seconds(unit.beats, plan.beat_seconds)
            film = [
                replace(clip, duration=seconds, is_photo=True) if clip.asset_id == first else clip
                for clip in film
                if clip.asset_id not in others
            ]
            shown_by |= dict.fromkeys(unit.chosen, first)
    for unit in units:
        if not unit.chosen:
            _put_between(film, unit, planned_seconds(unit.beats, plan.beat_seconds), shown_by)
    return film, shown_by


def _with_passages(film: list[AssemblyClip], plan: DynamicPlan) -> list[AssemblyClip]:
    """The shots of each themed moment together, where and when the last of them is."""
    for passage in plan.passages:
        order = in_place([clip.asset_id for clip in film], passage)
        if order is None:
            continue
        by_id = {clip.asset_id: clip for clip in film}
        last = by_id[[key for key in order if key in passage.shots][-1]]
        film = [
            replace(
                by_id[key],
                date=last.date,
                latitude=last.latitude,
                longitude=last.longitude,
                location_name=last.location_name,
            )
            if key in passage.shots
            else by_id[key]
            for key in order
        ]
    return film


def _as_long_as(unit: Unit, clip: AssemblyClip) -> AssemblyClip:
    if clip.asset_id != unit.chosen[0] or unit.seconds is None:
        return clip
    return replace(clip, duration=unit.seconds)


def _put_between(
    film: list[AssemblyClip], unit: Unit, seconds: float, shown_by: dict[str, str]
) -> None:
    """Add a unit that takes no shot's place: beside the one it names, or at either end."""
    order = [clip.asset_id for clip in film]
    before, after = unit.beside or (None, None)
    name = before or after or unit.anchor
    if unit.at in {OPENING, ENDING} and film:
        place = 0 if unit.at == OPENING else len(film)
    elif (key := shown_by.get(name or "", name)) in order:
        place = order.index(key) + (unit.at == AFTER or before is not None)
    else:
        return
    # Keep a day's standalone route before the following card, as in the fitted film.
    previous = unit.at == AFTER or unit.options.get("between_days")
    near = film[place - 1 if previous else min(place, len(film) - 1)]
    cuts = unit.kind == PASSAGE
    if cuts and place:
        film[place - 1] = replace(film[place - 1], outgoing_transition=CUT)
    drawn = replace(near, asset_id=unit.key, duration=seconds, is_photo=True)
    film.insert(place, replace(drawn, outgoing_transition=CUT) if cuts and after else drawn)
