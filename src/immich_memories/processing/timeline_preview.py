"""Lay out a film without rendering its cards or opening media files."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise
from pathlib import Path

from immich_memories.ending_timing import ending_borrow
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    TitleScreenSettings,
    transition_type,
)
from immich_memories.processing.assembly_engine import decide_transitions
from immich_memories.processing.film_timeline import (
    ShotTimes,
    fit_finished_film,
    lay_out,
    measure_film_timeline,
)
from immich_memories.processing.join_policy import CHAPTER_CARDS, fit_joins, overlap_seconds
from immich_memories.processing.map_move_timing import StillMapTiming
from immich_memories.processing.shot_layout import SharedSlot, grouped
from immich_memories.processing.slot_timing import SlotTiming, slot_entrances
from immich_memories.processing.timeline_budget import TimelinePlan
from immich_memories.processing.title_divider_planner import TitleDividerPlanner
from immich_memories.processing.title_inserter import title_borrow
from immich_memories.titles.generator import GeneratedScreen
from immich_memories.titles.map_way import MapWay


class _PreviewCards:
    """The divider planner only needs card paths; previews never open them."""

    def generate_month_divider(
        self, month: int, year: int | None = None, is_birthday_month: bool = False
    ) -> GeneratedScreen:
        return GeneratedScreen(Path(), 0, "month_divider")

    def generate_year_divider(self, year: int) -> GeneratedScreen:
        return GeneratedScreen(Path(), 0, "year_divider")

    def generate_location_card_screen(self, location_name: str) -> GeneratedScreen:
        return GeneratedScreen(Path(), 0, "location")

    def generate_location_move_screen(
        self,
        location_name: str,
        came_from: tuple[float, float],
        destination: tuple[float, float],
        seconds: float,
        frame_progress: Callable[[int, int], None] | None = None,
        way: MapWay | None = None,
    ) -> GeneratedScreen:
        return GeneratedScreen(Path(), seconds, "location")


def cards_before(clips: list[AssemblyClip], titles: TitleScreenSettings | None) -> dict[str, str]:
    """The month, year or place card right before each clip that has one, both by asset id."""
    if titles is None or not titles.enabled:
        return {}
    sequence = TitleDividerPlanner(_PreviewCards(), titles).select_divider_strategy(
        clips.copy(), None, titles.memory_type == "trip"
    )
    return {
        after.asset_id: before.asset_id
        for before, after in pairwise(sequence)
        if before.is_title_screen and not after.is_title_screen
    }


def _open_with_title(sequence: list[AssemblyClip], duration: float, deblurs: bool) -> None:
    """Put the title first; one that deblurs into its clip plays that clip's opening."""
    first = next((i for i, clip in enumerate(sequence) if not clip.is_title_screen), None)
    if deblurs and first is not None:
        held = sequence[first]
        sequence[first] = replace(held, duration=held.duration - title_borrow(held.duration))
    sequence.insert(
        0,
        AssemblyClip(
            Path(),
            duration,
            asset_id="title_screen",
            is_title_screen=True,
            outgoing_transition="cut" if deblurs else None,
        ),
    )


def _close_with_ending(sequence: list[AssemblyClip], duration: float) -> None:
    """Put the ending last; it plays the last clip's close, then cuts to itself."""
    if sequence:
        last = sequence[-1]
        tail = 0.0 if last.is_title_screen else ending_borrow(last.duration)
        sequence[-1] = replace(last, duration=last.duration - tail, outgoing_transition="cut")
    sequence.append(AssemblyClip(Path(), duration, asset_id="ending_screen", is_title_screen=True))


def _opening_seconds(titles: TitleScreenSettings, plan: TimelinePlan) -> float:
    """The title's planned length, or the trip's fly-over when it opens on one.

    The same condition as assembly's (a trip with stops, a title and a home to leave from,
    with map tiles allowed), and the same length: a map move from home to the stops. A trip that
    was recorded as a journey opens on all of its way, and says how long that takes.
    """
    if titles.memory_type != "trip" or not titles.trip_title_text:
        return plan.title_duration
    return _map_seconds(titles) or plan.title_duration


def _map_seconds(titles: TitleScreenSettings) -> float | None:
    """How long a trip's opening map takes, None when the film opens on a title."""
    if titles.trip_opening is not None:
        return titles.trip_opening.seconds
    stops = titles.trip_locations
    if not (titles.map_tiles and stops):
        return None
    if titles.home_lat is None or titles.home_lon is None:
        return (titles.trip_still or StillMapTiming.of(len(stops))).seconds
    return titles.map_move.intro_seconds((titles.home_lat, titles.home_lon), stops)


def _composed(
    clips: list[AssemblyClip], plan: TimelinePlan, titles: TitleScreenSettings
) -> tuple[list[AssemblyClip], TitleScreenSettings]:
    """The sequence assembly will compose, and the title settings the plan sized it with."""
    total = sum(clip.duration for clip in clips)
    ratio = min(1.0, plan.content_budget / total) if total > 0 else 1.0
    content = [
        replace(
            clip,
            duration=clip.duration * ratio,
            cells=tuple(replace(cell, duration=cell.duration * ratio) for cell in clip.cells),
        )
        for clip in clips
    ]
    settings = replace(
        titles,
        title_duration=plan.title_duration,
        month_divider_duration=plan.divider_duration,
        max_dividers=plan.max_dividers,
    )
    sequence = TitleDividerPlanner(_PreviewCards(), settings).select_divider_strategy(
        content, None, titles.memory_type == "trip"
    )
    if plan.title_duration > 0:
        map_intro = titles.memory_type == "trip" and any(c.latitude is not None for c in content)
        _open_with_title(sequence, _opening_seconds(titles, plan), not map_intro)
    if plan.ending_duration > 0:
        _close_with_ending(sequence, plan.ending_duration)
    return sequence, settings


def _sharing(
    clips: list[AssemblyClip], shared_slots: Sequence[Sequence[str]]
) -> list[AssemblyClip]:
    """One shot per shared slot (#2468), as long as its longest shot, with its shots as cells."""
    return [
        group[0]
        if len(group) == 1
        else replace(group[0], duration=max(c.duration for c in group), cells=tuple(group))
        for group in grouped(clips, shared_slots)
    ]


def seconds_on_screen(
    clips: list[AssemblyClip], shared_slots: Sequence[Sequence[str]] = ()
) -> float:
    """The seconds these shots hold: shots that share a slot count once, as in the render."""
    return sum(clip.duration for clip in _sharing(clips, shared_slots))


def _slots_at_length(
    sequence: list[AssemblyClip], transitions: Sequence[str], fade: float
) -> list[AssemblyClip]:
    """Each shared slot as long as the render makes it between the joins on either side."""
    slots = [
        SharedSlot.of((cell.asset_id, cell.duration, not cell.is_photo) for cell in clip.cells)
        for clip in sequence
        if clip.cells
    ]
    timed = iter(zip(slots, slot_entrances(slots), strict=True))
    joins = [0.0, *(overlap_seconds(kind, fade) for kind in transitions), 0.0]
    timed_sequence = []
    for index, clip in enumerate(sequence):
        if clip.cells:
            slot, entrance = next(timed)
            # A slot the title or the ending borrows from has less of its own time left.
            slot = replace(slot, seconds=clip.duration)
            timing = SlotTiming.of(slot, joins[index], joins[index + 1], entrance)
            clip = replace(clip, duration=timing.seconds)
        timed_sequence.append(clip)
    return timed_sequence


def preview_map_extra(
    clips: list[AssemblyClip],
    plan: TimelinePlan,
    titles: TitleScreenSettings,
    shared_slots: Sequence[Sequence[str]] = (),
) -> float:
    """Seconds the film's maps run past the title and cards they replace (on top of the film)."""
    sequence, settings = _composed(_sharing(clips, shared_slots), plan, titles)
    return measure_film_timeline(sequence, settings).map_extra_seconds


@dataclass(frozen=True)
class PlannedLayout:
    """A film laid out before it is drawn, as its song is shaped to it."""

    # Asset -> the second its shot cuts in: the middle of a fade, a shared slot's for each shot.
    joins: Mapping[str, float]
    # Seconds of the opening (a title, or a trip's map) and of the ending; 0 without one.
    opening: float
    ending: float
    seconds: float
    # First shot after a chapter card -> the second the card cuts in.
    cards: Mapping[str, float] = field(default_factory=dict)


def _laid_out(
    clips: list[AssemblyClip],
    plan: TimelinePlan,
    titles: TitleScreenSettings,
    transition: str,
    transition_duration: float,
    shared_slots: Sequence[Sequence[str]],
) -> tuple[list[AssemblyClip], list[str]]:
    sequence, _ = _composed(_sharing(clips, shared_slots), plan, titles)
    transitions = fit_joins(
        decide_transitions(sequence, transition_type(transition), transition_duration),
        [clip.duration for clip in sequence],
        transition_duration,
    )
    sequence = _slots_at_length(sequence, transitions, transition_duration)
    return fit_finished_film(
        sequence, transitions, transition_duration, requested=plan.target_duration
    ), transitions


def preview_layout(
    clips: list[AssemblyClip],
    plan: TimelinePlan,
    titles: TitleScreenSettings,
    transition: str,
    transition_duration: float,
    shared_slots: Sequence[Sequence[str]] = (),
) -> PlannedLayout:
    """Where each shot of the cut cuts in, on the film assembly will compose."""
    sequence, transitions = _laid_out(
        clips, plan, titles, transition, transition_duration, shared_slots
    )
    joins: dict[str, float] = {}
    cards: dict[str, float] = {}
    card_at = None
    start = overlap = 0.0
    for index, clip in enumerate(sequence):
        join = start + overlap / 2
        if clip.is_title_screen and clip.asset_id.startswith(CHAPTER_CARDS):
            card_at = join
        elif not clip.is_title_screen:
            if card_at is not None:
                cards[clip.asset_id] = card_at
                card_at = None
            for shot in clip.cells or (clip,):
                joins[shot.asset_id] = join
        overlap = (
            overlap_seconds(transitions[index], transition_duration)
            if index < len(transitions)
            else 0.0
        )
        start += clip.duration - overlap
    ends = (sequence[0], sequence[-1]) if sequence else ()
    opening, ending = [
        card.duration if card.asset_id == name else 0.0
        for card, name in zip(ends, ("title_screen", "ending_screen"), strict=False)
    ] or (0.0, 0.0)
    return PlannedLayout(joins, opening, ending, max(0.0, start), cards)


def preview_timeline(
    clips: list[AssemblyClip],
    plan: TimelinePlan,
    titles: TitleScreenSettings,
    transition: str,
    transition_duration: float,
    shared_slots: Sequence[Sequence[str]] = (),
) -> tuple[ShotTimes, float]:
    """Content starts and holds, plus film length, using the assembler's boundary policy.

    Shots that share a slot share its start and hold.
    """
    sequence, transitions = _laid_out(
        clips, plan, titles, transition, transition_duration, shared_slots
    )
    return lay_out(sequence, transitions, transition_duration)


def film_sequence(
    clips: list[AssemblyClip], titles: TitleScreenSettings | None
) -> list[AssemblyClip]:
    """The sequence assembly will compose around these clips, before any card is drawn.

    The title, cards and ending at their settings' lengths, and the first and last
    clips shortened by what the title and the ending borrow from them.
    """
    if titles is None or not titles.enabled:
        return clips.copy()
    trip = titles.memory_type == "trip"
    sequence = TitleDividerPlanner(_PreviewCards(), titles).select_divider_strategy(
        clips.copy(), None, trip
    )
    map_intro = bool(trip and titles.trip_locations and titles.trip_title_text)
    opening = (_map_seconds(titles) if map_intro else None) or titles.title_duration
    _open_with_title(sequence, opening, not map_intro)
    if titles.show_ending_screen:
        _close_with_ending(sequence, titles.ending_duration)
    return sequence
