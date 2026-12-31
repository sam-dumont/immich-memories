"""How two neighbouring shots join, and how much of each the join takes.

A join is one of four kinds. A cut butts the shots together. A fade dissolves one
into the next over the film's transition length, and a long fade does the same over
twice that. A dip takes the outgoing shot to the film's fade colour and brings the
next one up from it; the shots never overlap, so a dip costs the timeline nothing.

`smart` picks the kind from what the two shots are, never from chance: a cut inside
one moment (the same rule as selection's moments, 10 minutes and 2 km), a fade
between two moments of one day, a long fade when the day changes, and a dip into and
out of a chapter card (a month or year divider, a location card or map move), except
from a card into a shared slot (#2468): that one fades, since the slot opens on its own
colour wash and a dip would hold the screen on the fade colour before it.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.corpus.moment_grouping import (
    MOMENT_RADIUS_METRES,
    MOMENT_WINDOW_MINUTES,
    metres_between,
)
from immich_memories.config.unsupported import say_once
from immich_memories.processing.render_worker_abilities import draws_effects

if TYPE_CHECKING:
    from immich_memories.config.loader import Config

CUT = "cut"
FADE = "fade"
LONG_FADE = "long_fade"
DIP = "dip"

# The shares of a card between which the first picture's blur turns into the second one's.
PICTURES_CHANGE = (0.30, 0.68)

# How many transition lengths each kind takes from the shot on either side of it.
_EDGE_LENGTHS = {FADE: 1, LONG_FADE: 2, DIP: 1}
# How many of those the two shots share. A dip's halves follow each other.
_OVERLAP_LENGTHS = {FADE: 1, LONG_FADE: 2}
# Cards that open a chapter of the film; every other card is a title or the ending.
_CHAPTER_CARDS = ("month_divider_", "year_divider_", "location_")
# Sorts a shot known only to its day before that day's timed shots.
_DAWN = datetime.min.replace(tzinfo=UTC)
# A long fade that does not fit tries a plain one before it becomes a cut.
_SHORTER = {LONG_FADE: FADE, FADE: CUT, DIP: CUT}


def film_mode(asked: str | None, config: Config) -> str:
    """How a new film joins its shots: as asked, or as the settings say.

    A film with effects cuts straight where nobody chose anything: its own joins stand on
    cuts, and so does its beat. A film without them reads its joins from the shots, and so
    does one whose `smart` somebody wrote down (a flag, the environment, the config file or a
    saved setting): that word keeps the meaning it had when they wrote it.
    """
    defaults = config.defaults
    if asked is not None:
        return asked
    drawn = draws_effects(config)
    if drawn and "transition" not in defaults.model_fields_set:
        return CUT
    if drawn and defaults.transition == "smart":
        say_once(
            "Your settings say `defaults.transition: smart`, so this film fades between moments "
            "and gets no drawn joins. Remove that setting for straight cuts and drawn joins.",
            level=logging.INFO,
        )
    return str(defaults.transition)


def mode_without_effects(asked: str | None, config: Config) -> str:
    """How the same film joins its shots with effects off: its shots are chosen for that one."""
    return str(config.defaults.transition) if asked is None else asked


def edge_frames(kind: str, fade_frames: int) -> int:
    """Frames a join takes from the end of the shot before it, and the start of the one after."""
    return _EDGE_LENGTHS.get(kind, 0) * fade_frames


def overlap_frames(kind: str, fade_frames: int) -> int:
    """Frames the two shots of a join play at the same time, which the film is shorter by."""
    return _OVERLAP_LENGTHS.get(kind, 0) * fade_frames


def edge_seconds(kind: str, fade_seconds: float) -> float:
    """``edge_frames`` in seconds, for a timeline that is not counted in frames yet."""
    return _EDGE_LENGTHS.get(kind, 0) * fade_seconds


def overlap_seconds(kind: str, fade_seconds: float) -> float:
    """``overlap_frames`` in seconds, for a timeline that is not counted in frames yet."""
    return _OVERLAP_LENGTHS.get(kind, 0) * fade_seconds


def describe_joins(transitions: list[str]) -> str:
    """'12 cut, 7 fade, 2 dip': how many joins of each kind a film has."""
    kinds = sorted(set(transitions))
    return ", ".join(f"{transitions.count(kind)} {kind}" for kind in kinds) or "none"


def fitting_join(kind: str, before: float, after: float, fade_seconds: float) -> str:
    """The longest join of this kind's family both shots can give half their length to."""
    while kind != CUT and 2 * edge_seconds(kind, fade_seconds) > min(before, after):
        kind = _SHORTER[kind]
    return kind


def fit_joins(transitions: list[str], durations: list[float], fade_seconds: float) -> list[str]:
    """Every join shortened to what its two clips can give it, as the assembler plays it."""
    return [
        fitting_join(kind, durations[i], durations[i + 1], fade_seconds)
        for i, kind in enumerate(transitions)
    ]


@dataclass(frozen=True)
class ShotFacts:
    """What the join policy reads about one shot.

    `day` is the day on the picture's own clock; a shot known only to the day has
    no `taken_at`, and can still tell a new day from the same one. `shared` marks a
    shared slot, several shots on one canvas (#2468). `seconds` is how long it plays, where
    the cut has settled that.
    """

    taken_at: datetime | None = None
    place: tuple[float, float] | None = None
    card: str | None = None
    day: date | None = None
    shared: bool = False
    seconds: float | None = None

    def __post_init__(self) -> None:
        if self.day is None and self.taken_at is not None:
            object.__setattr__(self, "day", self.taken_at.date())

    @property
    def opens_chapter(self) -> bool:
        return self.card is not None and self.card.startswith(_CHAPTER_CARDS)


def parse_taken_at(value: object) -> datetime | None:
    """A capture time from a datetime or an RFC 3339 string; a bare day is not a time."""
    if isinstance(value, str) and "T" in value:
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    # A clock without a zone keeps its digits, so its day stays the day it shows.
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def clip_facts(clip: Any) -> ShotFacts:
    """The facts of an assembly clip: its card, or its capture time and place."""
    if getattr(clip, "is_title_screen", False):
        return ShotFacts(card=getattr(clip, "asset_id", "") or "card")
    taken_at = parse_taken_at(getattr(clip, "captured_at", None)) or parse_taken_at(
        getattr(clip, "date", None)
    )
    latitude, longitude = getattr(clip, "latitude", None), getattr(clip, "longitude", None)
    place = None if latitude is None or longitude is None else (float(latitude), float(longitude))
    return ShotFacts(taken_at=taken_at, place=place, shared=bool(getattr(clip, "cells", ())))


def _same_moment(before: ShotFacts, after: ShotFacts) -> bool:
    assert before.taken_at is not None and after.taken_at is not None  # noqa: S101
    gap = abs((after.taken_at - before.taken_at).total_seconds())
    if gap > MOMENT_WINDOW_MINUTES * 60:
        return False
    if before.place is None or after.place is None:
        # No GPS is not evidence of being elsewhere: time alone decides, as in selection.
        return True
    return metres_between(before.place, after.place) <= MOMENT_RADIUS_METRES


def smart_join(before: ShotFacts, after: ShotFacts) -> str:
    """The join `smart` gives two neighbouring shots."""
    if before.card is not None and after.shared:
        return FADE
    if before.opens_chapter or after.opens_chapter:
        return DIP
    if before.card is not None or after.card is not None:
        return FADE
    if before.day is not None and after.day is not None and before.day != after.day:
        return LONG_FADE
    if before.taken_at is None or after.taken_at is None:
        return FADE
    return CUT if _same_moment(before, after) else FADE


def in_capture_order(shots: Sequence[ShotFacts]) -> list[ShotFacts]:
    """The shots as the film plays them: by day and time, the undated ones last."""
    dated = sorted(
        (shot for shot in shots if shot.day is not None),
        key=lambda shot: (shot.day, shot.taken_at is not None, shot.taken_at or _DAWN),
    )
    return dated + [shot for shot in shots if shot.day is None]


def smart_join_lengths(shots: Sequence[ShotFacts], fade_seconds: float) -> list[float]:
    """Transition lengths `smart` overlaps at each join of these shots, in capture order.

    Between two shots of a settled length, it is the join they have room for: the film's own.
    """
    dated = [shot for shot in in_capture_order(shots) if shot.day is not None]
    lengths = []
    for before, after in pairwise(dated):
        kind = smart_join(before, after)
        if before.seconds is not None and after.seconds is not None:
            kind = fitting_join(kind, before.seconds, after.seconds, fade_seconds)
        lengths.append(float(_OVERLAP_LENGTHS.get(kind, 0)))
    # A shot with no date joins with a fade wherever it lands.
    return lengths + [1.0] * (len(shots) - len(dated))
