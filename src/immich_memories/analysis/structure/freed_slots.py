"""One more round for the slots the final duplicate review emptied.

The review refills a removed shot from the moments no slot ever took. On a film about one day
every moment already has its shot, so nothing is offered and the film goes short beside frames
nobody has seen. This runs once, on the reviewed cut: while the film is short of its length by
more than its tolerance, each slot left empty is offered the further frames of the story that
lost it. A film about one event has no tolerance: its length counts only shots it can find.

It never puts a repeat back. A frame joins only when candidate admission takes it beside the
whole cut: its standing, its audience, five minutes from every shot, and nothing the review
itself would call a repeat.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any

from immich_memories.analysis.facts.standing_facts import disqualifies_as_lone_carrier
from immich_memories.analysis.film.intent import EditorialIntent
from immich_memories.analysis.film.material import Material, Wall
from immich_memories.analysis.selection.completion import ACCEPTED_SHORTFALL_FRACTION
from immich_memories.analysis.selection.replacement_pool import period_rows
from immich_memories.analysis.selection.story_planner import StorySelection

Row = dict[str, Any]


def further_frames(
    intent: EditorialIntent,
    selection: StorySelection,
    material: Material,
    wall: Wall,
    partition_of: Callable[[str], str | None] | None,
) -> Callable[[Mapping[str, Any]], list[Row]]:
    """The pictures of a lost shot's own story, and of its partition on a film that has them.

    A picture with a pixel warning and no star is left out: it only ever ranks within its moment.
    A film about a person gets none: it never shows a second frame of a moment, and goes short.
    """
    if intent.story_shares:
        return lambda _lost: []
    row_of = period_rows(selection, material.units, wall.anchor_label)

    def standing_in(row: Row, lost: Mapping[str, Any]) -> bool:
        if row["story_episode"] != lost["story_episode"]:
            return False
        if partition_of and partition_of(str(row["taken"])) != partition_of(str(lost["taken"])):
            return False
        line = selection.lines.get(row["asset_id"], "")
        return bool(row.get("favourite")) or not disqualifies_as_lone_carrier(line)

    def frames(lost: Mapping[str, Any]) -> list[Row]:
        rows = (row_of(unit["asset_id"]) for units in material.units.values() for unit in units)
        return [row for row in rows if row is not None and standing_in(row, lost)]

    return frames


def refill_freed_slots(
    cut: Sequence[Row],
    freed: Sequence[Mapping[str, Any]],
    *,
    frames_for: Callable[[Mapping[str, Any]], Sequence[Row]],
    admits: Callable[[Row, Sequence[Row]], bool],
    seconds_of: Callable[[list[Row]], float],
    budget: float,
    tolerance: float = ACCEPTED_SHORTFALL_FRACTION,
) -> dict[str, Row]:
    """The frame that takes each ``freed`` shot's slot, by the asset id of the shot it follows.

    ``frames_for`` gives the pictures that may stand in for a lost shot: its own story's, so no
    story ever holds more of the film than it did before the review. A film within ``tolerance``
    of its ``budget`` is full.
    """
    film = list(cut)
    refused: set[str] = set()
    seated: dict[str, Row] = {}
    for lost in freed:
        if seconds_of(film) >= budget * (1 - tolerance):
            break
        passed_over = refused | {shot["asset_id"] for shot in film}
        kept = [
            str(shot["taken"]) for shot in film if shot["story_episode"] == lost["story_episode"]
        ]
        shots = Counter(shot.get("moment") for shot in film)
        spare = sorted(
            (row for row in frames_for(lost) if row["asset_id"] not in passed_over),
            key=lambda row: (
                not row.get("favourite"),
                shots[row.get("moment")],
                -_apart(str(row["taken"]), kept),
            ),
        )
        for row in spare:
            if seconds_of([*film, row]) <= budget and admits(row, film):
                film.append(row)
                seated[lost["asset_id"]] = row
                break
            refused.add(row["asset_id"])
    return seated


def _apart(taken: str, others: Sequence[str]) -> float:
    """Seconds from the nearest of ``others``: the frame furthest from what is shown is first."""
    when = datetime.fromisoformat(taken)
    return min(
        (abs((when - datetime.fromisoformat(other)).total_seconds()) for other in others),
        default=0.0,
    )
