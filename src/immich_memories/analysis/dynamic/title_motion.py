"""Extra time for moving title backgrounds over a film with still cards."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from immich_memories.analysis.dynamic.cut import SettledCut
    from immich_memories.config.loader import Config

# Added assembly seconds per second of card on two J4125 cores at 1080p.
# The ending already plays the borrowed clip in a plain film.
_OPENING = 9.30 / 3.5
_DIVIDER = 3.18 / 2.0


def _durations(config: Config, cut: SettledCut) -> tuple[float, float, float]:
    titles = config.title_screens
    if not titles.enabled or not cut.shots:
        return 0.0, 0.0, 0.0
    opening = titles.title_duration if cut.title_seconds is None else cut.title_seconds
    divider = titles.month_divider_duration if cut.divider_seconds is None else cut.divider_seconds
    ending = titles.ending_duration if cut.ending_seconds is None else cut.ending_seconds
    count = sum(shot.card is not None for shot in cut.shots)
    return opening, count * divider, ending


def title_estimate(config: Config, cut: SettledCut) -> float | None:
    """Price the actual cards left after the timeline capped or shortened them."""
    if not config.title_screens.animated_background:
        return None
    opening, dividers, _ = _durations(config, cut)
    return opening * _OPENING + dividers * _DIVIDER or None


def title_length(config: Config, cut: SettledCut) -> float:
    """Seconds the cards add to the cut, excluding time played from its own shots."""
    from immich_memories.ending_timing import ending_borrow
    from immich_memories.processing.title_inserter import title_borrow

    opening, dividers, ending = _durations(config, cut)
    if not (opening or ending):
        return dividers
    screens = cut.screens()
    first = max(shot.seconds for shot in screens[0])
    last = max(shot.seconds for shot in screens[-1])
    head = title_borrow(first) if opening else 0.0
    tail = ending_borrow(last - head if len(screens) == 1 else last) if ending else 0.0
    return opening + dividers + ending - head - tail
