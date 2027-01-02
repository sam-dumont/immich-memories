"""What one unit must hold on its own: enough time for what it shows, and pictures in their place."""

from __future__ import annotations

import math
from datetime import datetime, time, timedelta

from immich_memories.analysis.dynamic.cost import LIVE_HOLD, PARALLAX
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.live_holds import MAX_HOLD, MIN_HOLD
from immich_memories.analysis.dynamic.timing import (
    LEAST_EXTRA_SECONDS,
    LEAST_MEMBER_SECONDS,
    ROUNDING,
)
from immich_memories.analysis.dynamic.units import GROUP, RUN, Need, Unit
from immich_memories.processing.join_policy import parse_taken_at
from immich_memories.processing.speed_ramp import SPEED_RAMP
from immich_memories.shot_lengths import MIN_MOTION_SECONDS

__all__ = [
    "LOOKS_BACK",
    "TIME_PASSES",
    "check_dates",
    "check_moments",
    "check_one_side_of_cards",
    "need_of",
    "opens_on",
    "shot_seconds",
    "wall_clock",
    "whole_need",
]


# The option of a group that may show pictures from the whole stretch before it.
LOOKS_BACK = "looks_back"
# The option of a group whose pictures lead up to its last one, from anywhere earlier in the film.
TIME_PASSES = "time_passes"


def shot_seconds(unit: Unit, shot: CutShot, shortest_photo: float) -> tuple[float, float]:
    """How long the unit shows its shot, and the shortest it may be made."""
    seconds = shot.seconds if unit.seconds is None else unit.seconds
    speed = 1.0 if unit.speed is None else unit.speed
    shortest = min(shot.seconds, MIN_MOTION_SECONDS if shot.moving else shortest_photo)
    if not math.isfinite(seconds) or seconds < shortest - ROUNDING:
        raise ValueError("A shot must last long enough to see")
    if unit.effect == LIVE_HOLD:
        _check_live_hold(unit, shot, seconds, speed)
        return seconds, seconds
    if unit.effect == PARALLAX:
        _check_parallax(shot, seconds, speed)
        return shot.seconds, shot.seconds
    if seconds > shot.seconds + ROUNDING and unit.effect != SPEED_RAMP:
        raise ValueError("Only a speed ramp or Live Photo hold may last longer than its shot")
    if not math.isfinite(speed) or speed <= 0 or (speed != 1 and not shot.moving):
        raise ValueError("Only a moving shot has a speed")
    if seconds * speed > shot.seconds + ROUNDING:
        raise ValueError("A shot plays past the part of its source the cut chose")
    return seconds, shortest


def _check_parallax(shot: CutShot, seconds: float, speed: float) -> None:
    if shot.moving or speed != 1 or abs(seconds - shot.seconds) > ROUNDING:
        raise ValueError("A photo with parallax keeps its length")


def _check_live_hold(unit: Unit, shot: CutShot, seconds: float, speed: float) -> None:
    hold = float(unit.options.get("hold", 0.0))
    if not (shot.moving and shot.can_stand and not shot.overlap_after and speed == 1):
        raise ValueError("Only a playing Live Photo without speech may hold")
    if not MIN_HOLD <= hold <= MAX_HOLD or abs(seconds - hold - shot.seconds) > ROUNDING:
        raise ValueError("The Live Photo must play in full after its hold")


def need_of(unit: Unit, beat_seconds: float) -> Need:
    """What the unit needs with the pictures it has now."""
    need = next((need for need in unit.needs if need.pictures == len(unit.pictures)), None)
    if need is None:
        raise ValueError("The group has no layout for this many pictures")
    if not (math.isfinite(need.comfortable) and 0 < need.least <= need.comfortable):
        raise ValueError("The group's length isn't one a film can have")
    shown = LEAST_MEMBER_SECONDS * len(unit.chosen) + LEAST_EXTRA_SECONDS * len(unit.extra)
    if need.least * beat_seconds < shown - ROUNDING:
        raise ValueError("The group goes by too fast for the pictures it shows")
    return need


def whole_need(unit: Unit) -> Need:
    """The need its moments are counted in: the one for all its pictures, lost ones included."""
    if not unit.needs:
        raise ValueError("The group doesn't say how long it needs")
    return max(unit.needs, key=lambda need: need.pictures)


def check_moments(unit: Unit, beat_seconds: float) -> None:
    """Every moment falls inside the unit, and a chosen picture stays once it is in."""
    whole = whole_need(unit)
    end = whole.comfortable if unit.leaves is None else unit.leaves
    entries = [row.enters for row in unit.pictures if row.enters is not None]
    if any(not 0 <= at <= whole.comfortable for at in (*entries, end)):
        raise ValueError("A moment of the group falls outside it")
    if unit.kind == RUN and entries != sorted(entries):
        raise ValueError("A run shows its pictures one after the other")
    beat_at_least = beat_seconds * whole.least / whole.comfortable
    entering = [row for row in unit.pictures if row.enters is not None]
    until = [*entries[1:], end] if unit.kind == RUN and entries else [end] * len(entries)
    for row, start, leaves in zip(entering, entries, until, strict=True):
        if row.role == "chosen":
            seen = (leaves - start) * beat_at_least
            if seen < LEAST_MEMBER_SECONDS - ROUNDING:
                raise ValueError("A picture the film chose is gone before anyone sees it")


def check_one_side_of_cards(cut: SettledCut, start: int, end: int) -> None:
    """A card inside a group would come after pictures it announces, or go with them."""
    if any(shot.card for shot in cut.shots[start + 1 : end]):
        raise ValueError("A group stands on both sides of a card")


def wall_clock(taken_at: object) -> datetime | None:
    """A capture time as its own clock showed it, the one the film's cards and days follow."""
    parsed = parse_taken_at(taken_at)
    return None if parsed is None else parsed.replace(tzinfo=None)


def check_dates(unit: Unit, cut: SettledCut, start: int, end: int, *, after: bool = False) -> None:
    """The unit's extra pictures were taken where the film is when it shows them.

    The unit holds the shots from `start` up to `end`; with none, it stands before `start`, or
    right `after` the shot before that. An extra picture without a date can't be placed.

    A group that `LOOKS_BACK` may show what was taken since the film or its last card began, or
    since the day it names. Its pictures are never from after the shot that follows it.

    A group in which `TIME_PASSES` stands where its last picture was taken, or ends on a shot of the
    film; the ones before it are from any time since the film began.
    """
    repeated = unit.repeated
    if repeated:
        # The closing wall spans the film, including any fillers for its last row.
        start, end = 0, len(cut.shots)
    earliest, latest = _span(cut, start, end, after)
    earliest = min(earliest, _looks_back_to(unit, cut, start) or earliest)
    leads_up = unit.kind == GROUP and unit.options.get(TIME_PASSES)
    began = opens_on(cut.shots[0]) if leads_up else earliest
    for row in unit.pictures:
        if row.role == "chosen" or row.asset_id in repeated:
            continue
        taken = wall_clock(row.taken_at)
        if taken is None:
            raise ValueError("Nobody knows when an extra picture was taken")
        since = earliest if row is unit.pictures[-1] else began
        if not since <= taken <= latest:
            raise ValueError("An extra picture is from another part of the film")


def _looks_back_to(unit: Unit, cut: SettledCut, start: int) -> datetime | None:
    """The day a group that `LOOKS_BACK` names, or when the film or its last card began."""
    named = unit.options.get(LOOKS_BACK) if unit.kind == GROUP else None
    if not named:
        return None
    day = wall_clock(named) if isinstance(named, str) else None
    here = min(start, len(cut.shots) - 1)
    opening = next((n for n in range(here, 0, -1) if cut.shots[n].card), 0)
    return day or opens_on(cut.shots[opening])


def _span(cut: SettledCut, start: int, end: int, after: bool) -> tuple[datetime, datetime]:
    """The dates between the film's shot or card before the unit, and the one after it."""
    shots = cut.shots
    first, last = (start - 1, start - 1) if after else (start, max(end - 1, start))
    before = shots[first - 1] if first else None
    if after:
        earliest = _taken(shots[first])
    elif before is None or shots[first].card:
        earliest = opens_on(shots[first])
    else:
        earliest = _taken(before)
    if start == end and not after:
        return earliest, _taken(shots[start])
    following = shots[last + 1] if last + 1 < len(shots) else None
    if following is None:
        return earliest, datetime.combine(_taken(shots[last]), time.max)
    if following.card is None:
        return earliest, _taken(following)
    # A place card has no date of its own: past the last picture before it, nobody can tell.
    opens = _taken(shots[last])
    if counts_time(following.card):
        opens = opens_on(following) - timedelta(microseconds=1)
    return earliest, opens


def counts_time(card: str) -> bool:
    """Whether a card names a month or a year; any other says where the film arrives."""
    return card.startswith(("month_divider_", "year_divider_"))


def _taken(shot: CutShot) -> datetime:
    if shot.taken_at is None:
        raise ValueError("Nobody knows where the film is when the group shows")
    return shot.taken_at


def opens_on(shot: CutShot) -> datetime:
    """When the part of the film that starts with this shot starts: its card's month or year, the
    first picture of its place, or the film's first day."""
    taken = _taken(shot)
    day = datetime.combine(taken, time.min)
    card = shot.card or ""
    if card.startswith("month_divider_"):
        return day.replace(day=1)
    if card.startswith("year_divider_"):
        return day.replace(month=1, day=1)
    return taken if card else day
