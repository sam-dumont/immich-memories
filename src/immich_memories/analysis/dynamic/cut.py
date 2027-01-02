"""The settled cut as the dynamic step reads it: its shots, their time, what moving some frees."""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from itertools import chain, pairwise
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.clips.budget import MIN_CARRIER_SECONDS, NOMINAL_STILL_SECONDS
from immich_memories.analysis.dynamic.planned import PlannedEffects
from immich_memories.analysis.dynamic.units import Passage
from immich_memories.analysis.film.material import LONGEST_STILL_SECONDS
from immich_memories.analysis.structure.group_material import GroupMaterial
from immich_memories.planning.memory_length import LONGEST_FILM_SECONDS
from immich_memories.processing.join_policy import ShotFacts, overlap_seconds, smart_join
from immich_memories.processing.shot_layout import SharedSlot
from immich_memories.processing.slot_timing import SlotTiming, slot_entrances

if TYPE_CHECKING:
    from immich_memories.analysis.clips.peak_action import Action
    from immich_memories.analysis.clips.shot_actions import ShotPart
    from immich_memories.analysis.clips.walk_readings import WalkReadings
    from immich_memories.analysis.dynamic.looks import ShotLook
    from immich_memories.analysis.dynamic.opening_finder import OpenedPhoto
    from immich_memories.analysis.dynamic.walk_finder import MovingVideo

__all__ = ["CutShot", "SettledCut", "join_overlaps", "longest_photo", "read_only"]


def longest_photo(photo_seconds: float) -> float:
    """The longest a photo is ever held, for the configured photo duration."""
    return photo_seconds + LONGEST_STILL_SECONDS - NOMINAL_STILL_SECONDS


def join_overlaps(shots: Sequence[ShotFacts], mode: str, duration: float) -> list[float]:
    """Seconds each shot's join overlaps the next one, 0 for the last."""
    if mode == "crossfade":
        overlaps = [duration for _ in shots[1:]]
    elif mode == "smart":
        overlaps = [overlap_seconds(smart_join(*pair), duration) for pair in pairwise(shots)]
    else:
        overlaps = [0.0 for _ in shots[1:]]
    return [*overlaps, 0.0] if shots else []


def read_only(value: Any) -> Any:
    """A copy of JSON-like data that nobody can change, all the way down."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: read_only(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(read_only(item) for item in value)
    if isinstance(value, set | frozenset):
        return frozenset(read_only(item) for item in value)
    return value


@dataclass(frozen=True, slots=True)
class CutShot:
    """One shot of the cut. `moving` is a video, or a Live Photo that plays."""

    asset_id: str
    seconds: float
    moving: bool = False
    # It moves, but it is a Live Photo without speech: a group may show its photo, and it may end
    # earlier to make room for one.
    can_stand: bool = False
    favourite: bool = False
    # The shots on screen together with this one, itself included; empty for a shot on its own.
    slot: tuple[str, ...] = ()
    # Seconds its join runs over the next shot, which the film gets back when the join goes.
    overlap_after: float = 0.0
    # When it was taken, on its own clock; None when nobody knows. In a passage, the date of the
    # place it plays at, so that whatever goes by date fits there.
    taken_at: datetime | None = None
    # Latitude and longitude; None when nobody knows.
    place: tuple[float, float] | None = None
    # The month, year or place card the film shows right before it, by the card's own id.
    card: str | None = None
    # Everything selection wrote about it, read-only.
    facts: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    # When it was really taken, for a shot that plays among those of another day.
    moved_from: datetime | None = None

    @property
    def own_date(self) -> datetime | None:
        """When it was taken, wherever the film shows it."""
        return self.moved_from or self.taken_at


def _unseen(_asset_id: str) -> None:
    return None


def _on_screen(screens: Sequence[tuple[CutShot, ...]]) -> float:
    return sum(max(s.seconds for s in screen) - screen[-1].overlap_after for screen in screens)


@dataclass(frozen=True, slots=True)
class SettledCut:
    """The whole cut in the film's order: what a maker reads, and what a plan is checked against."""

    shots: tuple[CutShot, ...]
    longest_photo: float
    shortest_photo: float = MIN_CARRIER_SECONDS
    # Seconds one more shot overlaps its neighbours by, when every join of the film fades.
    overlap_of_one_more: float = 0.0
    # How long one fade is where somebody chose `smart`: how the shots join is then read from the
    # shots, and nothing is drawn. None in any other film.
    smart_fade: float | None = None
    # Seconds of shots the film was allowed. What the cut left unused is there for its effects.
    allowed_seconds: float = 0.0
    # How much longer than that its effects may make it: nothing when somebody asked for a length.
    may_grow: float = math.inf
    seed: int = 0
    beat_seconds: float = 0.0
    # Shots and extra pictures the makers before this one already used.
    taken: frozenset[str] = frozenset()
    # The effects those makers planned, where, and of what kind.
    planned: PlannedEffects = PlannedEffects()
    # The photos that may move into a group and the extra pictures around them, still free.
    material: GroupMaterial = GroupMaterial()
    # The stretches about one subject, whose shots already stand together (`passages.arranged`).
    passages: tuple[Passage, ...] = ()
    # What a shot looks like, read when a maker asks; None when nobody can say.
    look: Callable[[str], ShotLook | None] = field(default=_unseen, compare=False)
    # The video a shot plays, and who is on it; None for a photo and for a Live Photo.
    video: Callable[[str], MovingVideo | None] = field(default=_unseen, compare=False)
    # The pixels of a photo of the cut; None for a video, and without a preview.
    photo: Callable[[str], OpenedPhoto | None] = field(default=_unseen, compare=False)
    # Only the original can say whether the photo has usable depth.
    has_depth: Callable[[str], bool] = field(default=lambda _asset_id: False, compare=False)
    # Reads who walks through a video, for a maker that asks; None where nothing can.
    walks: WalkReadings | None = field(default=None, compare=False)
    # The part of its clip a video shows and the action in it, the same way; None without one.
    action: Callable[[str], tuple[ShotPart, Action] | None] = field(default=_unseen, compare=False)
    camera_shifts: Callable[[ShotPart], list[tuple[float, float]]] | None = field(
        default=None, compare=False
    )

    # The settled timeline may shorten cards. None keeps the configured times.
    title_seconds: float | None = None
    divider_seconds: float | None = None
    ending_seconds: float | None = None
    # The whole film, cards included. Slots may run past it up to ten minutes.
    target_seconds: float | None = None

    @property
    def smart_joins(self) -> bool:
        return self.smart_fade is not None

    def screens(self) -> list[tuple[CutShot, ...]]:
        """The shots by what is on screen: neighbours that share a slot are one screen."""
        screens: list[tuple[CutShot, ...]] = []
        for shot in self.shots:
            if screens and shot.slot and screens[-1][-1].slot == shot.slot:
                screens[-1] = (*screens[-1], shot)
            else:
                screens.append((shot,))
        return screens

    @property
    def seconds(self) -> float:
        """The film time of the cut's shots, joins between them taken off."""
        screens = self.screens()
        return _on_screen(screens) + (screens[-1][-1].overlap_after if screens else 0.0)

    @property
    def unused_seconds(self) -> float:
        """What selection was allowed and found no pictures for."""
        left = self.allowed_seconds - self.seconds
        target = self.target_seconds or self.allowed_seconds
        if left <= 0 or target > LONGEST_FILM_SECONDS or not any(shot.slot for shot in self.shots):
            return max(0.0, left)
        # A slot frees all but its longest shot. Its entrance, exit and time to
        # look at the other photos already have a claim on those seconds.
        screens = self.screens()
        slots = {
            i: SharedSlot.of((s.asset_id, s.seconds, s.moving) for s in screen)
            for i, screen in enumerate(screens)
            if len(screen) > 1
        }
        entrances = slot_entrances(tuple(slots.values()))
        extra = 0.0
        for (i, slot), entrance in zip(slots.items(), entrances, strict=True):
            before = screens[i - 1][-1].overlap_after if i else 0.0
            after = screens[i][-1].overlap_after
            extra += SlotTiming.of(slot, before, after, entrance).seconds - slot.seconds
        beyond = max(0.0, LONGEST_FILM_SECONDS - target - self.may_grow)
        return max(0.0, left - max(0.0, extra - beyond))

    def with_its_fades(self) -> SettledCut:
        """The cut with the fades its shots have where they stand now, in a film that reads them
        from the shots. Those of a passage are when and where its last one is, as in the render."""
        if self.smart_fade is None:
            return self
        by_id = {shot.asset_id: shot for shot in self.shots}
        stands = {key: by_id[p.shots[-1]] for p in self.passages for key in p.shots}
        read = [stands.get(shot.asset_id, shot) for shot in self.shots]
        fades = join_overlaps(
            [ShotFacts(shot.taken_at, shot.place) for shot in read], "smart", self.smart_fade
        )
        shots = zip(self.shots, fades, strict=True)
        return replace(self, shots=tuple(replace(s, overlap_after=fade) for s, fade in shots))

    def freed_seconds(self, asset_ids: Collection[str]) -> float:
        """The film time these shots free when they move into one unit.

        A guide for a maker, not a limit: a group takes what its pictures need (`Need`).

        A shared screen counts once, and the joins that go between them are taken off: a film
        with fewer overlaps runs longer. Raises `ValueError` for shots that can't move together:
        they have to be photos of the cut (a Live Photo without speech is one), in a row, with both halves of a shared screen.
        """
        wanted = set(asset_ids)
        moved = [screen for screen in self.screens() if wanted & {s.asset_id for s in screen}]
        shots = list(chain.from_iterable(moved))
        if not wanted or {shot.asset_id for shot in shots} != wanted:
            raise ValueError("A unit takes shots the cut doesn't have, or half a shared screen")
        first = self.shots.index(shots[0])
        if self.shots[first : first + len(shots)] != tuple(shots):
            raise ValueError("A unit takes shots that aren't in a row")
        if any(shot.moving and not shot.can_stand for shot in shots):
            raise ValueError("A video, or a Live Photo with speech, stays a shot of its own")
        return _on_screen(moved) + moved[-1][-1].overlap_after
