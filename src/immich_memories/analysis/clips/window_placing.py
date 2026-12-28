"""Give every kept video its part, for the length asked of it."""

from __future__ import annotations

from collections.abc import Callable

from immich_memories.analysis.clips.budget import MIN_CARRIER_SECONDS
from immich_memories.analysis.clips.inside_part import choose_inside
from immich_memories.analysis.clips.speech import padded_utterances
from immich_memories.analysis.clips.video_windows import (
    LAST_CUT,
    Facts,
    choose_shorter_window,
    choose_window,
)
from immich_memories.speech.cuts import set_duration

# On a video that gets shorter: the `LastCut` its new one must lie inside.
INSIDE = "inside"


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
) -> list[dict]:
    """Start each kept video where its hold shows the most; every other carrier passes through.

    ``facts_for(asset_id, hold)`` answers what the clip shows and says; ``buffer`` is the room a
    cut leaves around a sentence. A video that already has a start (an owner's edit), plays
    whole, or could not be read keeps its interval.
    A video asked for a cut shorter than its `LAST_CUT` gets a start only when it holds one, and
    so does one asked for a cut `INSIDE` the part it plays, which may be longer than asked.
    """
    placed = []
    for carrier in carriers:
        raw = float(carrier.get("raw_seconds") or 0.0)
        hold = carrier["seconds"]
        movable = carrier["kind"] == "video" and "start_time" not in carrier and raw > hold
        facts = facts_for(carrier["asset_id"], hold) if movable else None
        if facts is not None and INSIDE in carrier:
            carrier = _inside_its_part(carrier, facts, buffer)
        elif facts is not None and LAST_CUT in carrier:
            shorter = choose_shorter_window(facts, carrier[LAST_CUT], duration=raw, hold=hold)
            if shorter is not None:
                carrier = carrier | {"start_time": shorter}
                set_duration(carrier, hold)
        elif facts is not None:
            start = choose_window(
                facts.activity,
                duration=raw,
                hold=hold,
                speech=facts.speech,
                loudness=facts.loudness,
                obstructed=facts.obstructed,
            )
            carrier = carrier | {"start_time": start}
            set_duration(carrier, hold)
        placed.append(carrier)
    return placed
