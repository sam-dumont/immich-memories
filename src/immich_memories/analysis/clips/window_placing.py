"""Give every kept video its part, for the length asked of it."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol

from immich_memories.analysis.clips.budget import MIN_CARRIER_SECONDS
from immich_memories.analysis.clips.happening import Moment, part_to_play
from immich_memories.analysis.clips.inside_part import choose_inside
from immich_memories.analysis.clips.speech import padded_utterances
from immich_memories.analysis.clips.video_windows import (
    GROWN_FROM,
    LAST_CUT,
    Facts,
    choose_shorter_window,
    choose_window,
)
from immich_memories.speech.cuts import set_duration

# On a video that gets shorter: the `LastCut` its new one must lie inside.
INSIDE = "inside"


class Moments(Protocol):
    def __call__(self, asset_id: str, around: float) -> Sequence[Moment]: ...

    def shows_somebody_known(self, asset_id: str) -> bool: ...

    def speech(self, asset_id: str, hold: float) -> Sequence[tuple[float, float]]: ...


def _part(
    carrier: dict, facts: Facts, first: float, moments: Moments | None
) -> tuple[float, float]:
    """Where a video starts and how long it plays. ``first`` is the hold it had before the film's
    free time made it longer: that time only goes to a part that goes on showing something.

    Once its pictures were looked at, the sizes of its frames say nothing more: rain on the lens
    makes them as large as a rider does. What is heard still decides where the pictures don't.
    """
    raw, longest = carrier["raw_seconds"], carrier["seconds"]

    def window(hold: float, changes: Sequence[tuple[float, float]]) -> float:
        return choose_window(
            changes,
            duration=raw,
            hold=hold,
            speech=facts.speech,
            loudness=facts.loudness,
            obstructed=facts.obstructed,
        )

    if moments is not None:
        asset_id, heard = carrier["asset_id"], window(first, ())
        part = part_to_play(
            moments(asset_id, window(first, facts.activity) + first / 2),
            otherwise=heard,
            hold=first,
            longest=longest,
            duration=raw,
            speech=facts.speech,
            known=moments.shows_somebody_known(asset_id),
            obstructed=facts.obstructed,
        )
        if part is not None:
            return part
    return window(longest, facts.activity), longest


def _inside_its_part(carrier: dict, facts: Facts, buffer: float) -> dict:
    cut = choose_inside(
        facts,
        carrier[INSIDE],
        hold=carrier["seconds"],
        shortest=MIN_CARRIER_SECONDS,
        sentences=padded_utterances(facts.speech, carrier["raw_seconds"], buffer),
    )
    if cut is None:
        return carrier
    placed = carrier | {"start_time": cut.start, "speech_regions": cut.speech}
    set_duration(placed, cut.seconds)
    return placed


def place_windows(
    carriers: list[dict],
    facts_for: Callable[[str, float], Facts | None],
    *,
    buffer: float = 0.0,
    moments: Moments | None = None,
) -> list[dict]:
    """Start each kept video where its hold shows the most; every other carrier passes through.

    ``facts_for(asset_id, hold)`` answers what the clip shows and says; ``buffer`` is the room a
    cut leaves around a sentence; ``moments`` what each half second of it shows. A video that already has a start (an owner's edit), plays
    whole, or could not be read keeps its interval.
    A video asked for a cut shorter than its `LAST_CUT` gets a start only when it holds one, and
    so does one asked for a cut `INSIDE` the part it plays, which may be longer than asked.
    """
    placed = []
    for carrier in carriers:
        first = carrier.get(GROWN_FROM, carrier["seconds"])
        carrier = {key: value for key, value in carrier.items() if key != GROWN_FROM}
        raw = float(carrier.get("raw_seconds") or 0.0)
        hold = carrier["seconds"]
        movable = carrier["kind"] == "video" and "start_time" not in carrier and raw > first
        facts = facts_for(carrier["asset_id"], hold) if movable else None
        if facts is not None and INSIDE in carrier:
            carrier = _inside_its_part(carrier, facts, buffer)
        elif facts is not None and LAST_CUT in carrier:
            shorter = choose_shorter_window(facts, carrier[LAST_CUT], duration=raw, hold=hold)
            if shorter is not None:
                carrier = carrier | {"start_time": shorter}
                set_duration(carrier, hold)
        elif facts is not None:
            start, seconds = _part(carrier, facts, first, moments)
            carrier = carrier | {"start_time": start}
            set_duration(carrier, seconds)
        placed.append(carrier)
    return placed
