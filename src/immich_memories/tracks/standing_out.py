"""How much an outing stands out: the same four questions for every way to move, each answered by a
share from 0 to 1.

How long it was for this person, how photographed for this film, how much of its day it was, and how
new its route is. All four compare with the person's own outings and days, so a short walk can stand
out for one person where a long ride is ordinary for another, and a commute sinks by itself. Where
there is nothing to compare with the answer is a half.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import astuple, dataclass

from immich_memories.tracks import rules
from immich_memories.tracks.files import Span
from immich_memories.tracks.outings import apart, family_of, speed_of

__all__ = ["History", "Standing", "are_alike", "rank_among"]


@dataclass(frozen=True)
class Standing:
    """The four shares of one outing."""

    long: float
    photographed: float
    of_its_day: float
    new: float

    @property
    def score(self) -> float:
        shares = astuple(self)
        return sum(shares) / len(shares)


def rank_among(value: float, others: Sequence[float]) -> float:
    """The share of the others this one is above, one as high counting for half; a half without
    any, and nearer to it the fewer there are."""
    below = sum(1 for other in others if other < value)
    as_high = sum(1 for other in others if other == value)
    return (below + (as_high + 1) / 2) / (len(others) + 1)


class History:
    """Every outing the app keeps a recording of, whoever's it is, to compare one with."""

    def __init__(self, spans: Iterable[Span]) -> None:
        self._spans = tuple(spans)

    def _alike(self, span: Span) -> list[Span]:
        """The others at a similar speed: the same kilometres mean different days on foot and on
        a bicycle, whatever a file calls them."""
        kmh = speed_of(span)
        return [
            other
            for other in self._spans
            if other != span
            and kmh / rules.SIMILAR_SPEED <= speed_of(other) <= kmh * rules.SIMILAR_SPEED
        ]

    def length_rank(self, span: Span) -> float:
        """How long it was among this person's own that went about as fast."""
        return rank_among(span.metres, [other.metres for other in self._alike(span)])

    def hours_rank(self, span: Span) -> float:
        """How long it took among all of their own: getting around is over sooner than what
        somebody goes out for."""
        others = [_moving(other) for other in self._spans if other != span]
        return rank_among(_moving(span), others)

    def is_long(self, span: Span) -> bool:
        return self.length_rank(span) >= rules.LONG_SHARE

    def is_high(self, span: Span) -> bool:
        climbs = [other.climb for other in self._alike(span) if other.climb is not None]
        return bool(span.climb) and rank_among(span.climb or 0.0, climbs) >= rules.LONG_SHARE

    def times_done(self, span: Span) -> int:
        """How many others went the same way."""
        return sum(1 for other in self._alike(span) if _same_route(span, other))


def are_alike(one: Span, other: Span) -> bool:
    """Whether a film that shows the one has seen the other: the same way to move, through about
    the same landscape. One that nobody knows is no other."""
    if family_of(one) is not family_of(other):
        return False
    if one.climb is None or other.climb is None:
        return True
    steep = [span.climb / max(span.metres, 1.0) for span in (one, other) if span.climb is not None]
    return max(steep) - min(steep) < rules.OTHER_LANDSCAPE


def _moving(span: Span) -> float:
    return span.timer or span.seconds


def _same_route(one: Span, other: Span) -> bool:
    """The same way there, or the same way back."""
    if abs(one.metres - other.metres) > rules.SAME_ROUTE_LENGTH_SHARE * one.metres:
        return False
    if (
        apart(one.farthest, other.farthest) > 2 * rules.SAME_ROUTE_M
        and apart(one.farthest, other.origin) > 2 * rules.SAME_ROUTE_M
    ):
        return False
    ways = ((one.origin, one.finish), (one.finish, one.origin))
    return any(
        apart(start, other.origin) <= rules.SAME_ROUTE_M
        and apart(end, other.finish) <= rules.SAME_ROUTE_M
        for start, end in ways
    )
