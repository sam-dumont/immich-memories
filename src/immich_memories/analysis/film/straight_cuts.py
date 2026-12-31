"""The chosen shots at the lengths they play when they cut straight into each other.

A film without effects joins many of its shots with a fade, in which two of them play at once. A
film with effects shows the same shots, all of them and in the same order, and cuts where each
fade was half over. So it runs as long, and no shot has to leave because the fades did.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from itertools import groupby, pairwise
from math import floor
from typing import TYPE_CHECKING, Any

from immich_memories.processing.join_policy import (
    ShotFacts,
    fit_joins,
    overlap_seconds,
    parse_taken_at,
    smart_join,
)

if TYPE_CHECKING:
    from immich_memories.api.models import Asset

__all__ = ["seconds_on_screen", "shot_facts", "without_fades"]

Row = Mapping[str, Any]
_STILLS = ("still", "live-still")


def _screens(shots: Sequence[Row]) -> list[list[Row]]:
    """The shots by what is on screen: neighbours in one slot share it."""

    def screen(shot: Row) -> tuple[str, ...]:
        slot = tuple(shot.get("slot") or ())
        return slot if len(slot) > 1 else (shot["asset_id"],)

    return [list(rows) for _, rows in groupby(shots, key=screen)]


def seconds_on_screen(shots: Sequence[Row]) -> float:
    """How long these shots play one after the other, a shared screen counted once."""
    return sum(max(float(row["seconds"]) for row in screen) for screen in _screens(shots))


def shot_facts(asset: Asset) -> ShotFacts:
    """What a join reads about a picture, before there is a clip of it."""
    exif = asset.exif_info
    place = None
    if exif is not None and exif.latitude is not None and exif.longitude is not None:
        place = (exif.latitude, exif.longitude)
    return ShotFacts(taken_at=parse_taken_at(asset.local_taken_at), place=place)


def without_fades(
    shots: Sequence[Row], facts: Mapping[str, ShotFacts], mode: str, fade_seconds: float
) -> list[dict[str, Any]]:
    """The same shots without the half of every fade that the shot beside them had on screen.

    What somebody says is never cut: such a video stays longer, and the film with it.
    """
    if not shots or mode not in {"smart", "crossfade"}:
        return [dict(shot) for shot in shots]
    screens = _screens(shots)
    lengths = [seconds_on_screen(screen) for screen in screens]
    kinds = [
        "fade"
        if mode == "crossfade"
        else smart_join(facts[a[-1]["asset_id"]], facts[b[0]["asset_id"]])
        for a, b in pairwise(screens)
    ]
    halves = [
        overlap_seconds(kind, fade_seconds) / 2 for kind in fit_joins(kinds, lengths, fade_seconds)
    ]
    return [
        _shorter(shot, before, after)
        for screen, before, after in zip(screens, [0.0, *halves], [*halves, 0.0], strict=True)
        for shot in screen
    ]


def _shorter(shot: Row, before: float, after: float) -> dict[str, Any]:
    """One shot without these seconds at its start and its end."""
    if shot["kind"] in _STILLS:
        return {**shot, "seconds": round(shot["seconds"] - before - after, 6)}
    if "start_time" not in shot or shot.get("speech_regions") is None:
        # Nobody can say what would be cut off.
        return dict(shot)
    if shot["kind"] != "video":
        # A Live Photo plays from its start.
        before, after = 0.0, before + after
    start = float(shot["start_time"])
    end = float(shot.get("end_time", start + shot["seconds"]))
    said = [(a, b) for a, b in shot["speech_regions"] if a < end and b > start]
    first, last = min((a for a, _ in said), default=end), max((b for _, b in said), default=start)
    opens, closes = min(before, max(0.0, first - start)), min(after, max(0.0, end - last))
    if not opens and not closes:
        return dict(shot)
    # An end nobody cuts stays the very number it was, so that it is still its source's own.
    # A cut end is a whole centisecond, never a later one.
    start = _centiseconds(start + opens) if opens else start
    end = _centiseconds(end - closes) if closes else end
    return {**shot, "start_time": start, "end_time": end, "seconds": round(end - start, 6)}


def _centiseconds(seconds: float) -> float:
    """This time, or the last whole centisecond before it."""
    return floor(round(seconds * 100, 4)) / 100
