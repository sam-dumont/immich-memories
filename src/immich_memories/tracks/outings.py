"""One outing, from one recording or several, against everything else the folder holds."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from immich_memories.tracks import rules
from immich_memories.tracks.files import Place, Span, TrackFile
from immich_memories.tracks.line import metres_between
from immich_memories.tracks.measuring import ON_FOOT, together
from immich_memories.tracks.rules import SportFamily

_FAMILIES = {
    SportFamily.FOOT: ON_FOOT,
    SportFamily.RUN: ("run", "trail_run", "track_run"),
    SportFamily.RIDE: ("cycl", "bik", "ride", "e_bik", "ebik", "gravel", "mountain_bik"),
    SportFamily.SKI: (
        "ski",
        "snowboard",
        "alpine_ski",
        "downhill_ski",
        "resort_ski",
        "backcountry_ski",
        "cross_country_ski",
        "nordic_ski",
    ),
    SportFamily.MOTOR: ("driv", "motor", "flying", "boating", "snowmobil", "auto"),
}


class Special(StrEnum):
    """What makes one day's route stand out, for a film to vary what it shows."""

    EVENT = "event"
    LONG_FOR_THEM = "long_for_them"
    HIGH_FOR_THEM = "high_for_them"
    LONGEST = "longest_of_the_film"
    HIGHEST = "highest_of_the_film"
    MOST_PICTURES = "most_pictures"
    NEW_PLACE = "new_place"
    MOVED_ON = "moved_on"


def family_of(span: Span) -> SportFamily:
    """The label's family, unless the speed says that the label is wrong or there is none."""
    kmh = span.metres / max(span.seconds, 1.0) * 3.6
    named = next(
        (f for f, stems in _FAMILIES.items() if span.sport.startswith(stems)), SportFamily.OTHER
    )
    if named is SportFamily.MOTOR or kmh > rules.MOTOR_KMH:
        return SportFamily.MOTOR
    if named in {SportFamily.FOOT, SportFamily.RUN} and kmh > rules.FOOT_MOST_KMH:
        return SportFamily.RIDE
    return named


def apart(one: Place, other: Place) -> float:
    """Metres between two stored places."""
    return float(metres_between(*one, *other))


@dataclass(frozen=True)
class Stretch:
    """One recording of a file: the `number`th."""

    track: TrackFile
    number: int
    span: Span


@dataclass(frozen=True)
class Recorded:
    """One outing: its recordings in order, and what is known of them together."""

    stretches: tuple[Stretch, ...]
    span: Span

    def goes_on_in(self, after: Span) -> bool:
        """Whether a recording is the same outing after a break."""
        pause = after.start - self.span.end
        return (
            -rules.SAME_OUTING_OVERLAP_S <= pause <= rules.SAME_OUTING_S
            and after.end - self.span.start <= rules.SAME_OUTING_MOST_S
            and family_of(after) is family_of(self.span)
            and apart(self.span.finish, after.origin) <= rules.SAME_OUTING_M
        )

    def with_next(self, stretch: Stretch) -> Recorded:
        before, after = self.span, stretch.span
        longest = max(before, after, key=lambda span: span.metres)
        span = replace(
            longest,
            start=before.start,
            end=max(before.end, after.end),
            metres=before.metres + after.metres,
            climb=added(before.climb, after.climb),
            length_by=together((before.length_by, after.length_by)),
            timer=added(before.timer, after.timer),
            origin=before.origin,
            finish=after.finish,
            farthest=max(before.farthest, after.farthest, key=lambda p: apart(before.origin, p)),
        )
        return Recorded((*self.stretches, stretch), span)


def added(*totals: float | None) -> float | None:
    """What several recordings come to; unknown as soon as one of them is."""
    known = [total for total in totals if total is not None]
    return sum(known) if len(known) == len(totals) else None


def outings_in(tracks: Iterable[TrackFile]) -> list[Recorded]:
    """Every outing of the files, oldest first, a watch stopped at lunch and started again as one."""
    stretches = [
        Stretch(track, number, span) for track in tracks for number, span in enumerate(track.spans)
    ]
    done: list[Recorded] = []
    recent: list[Recorded] = []
    for stretch in sorted(stretches, key=lambda s: (s.span.start, s.span.end, s.track.id)):
        over = [r for r in recent if stretch.span.start - r.span.end > rules.SAME_OUTING_S]
        done += over
        recent = [r for r in recent if r not in over]
        same = [r for r in recent if r.goes_on_in(stretch.span)]
        if not same:
            recent.append(Recorded((stretch,), stretch.span))
            continue
        # Two people out together: each recording goes on from the one that stopped last before it.
        before = max(same, key=lambda r: r.span.end)
        recent[recent.index(before)] = before.with_next(stretch)
    return sorted([*done, *recent], key=lambda r: r.span.start)


class History:
    """Every outing the app keeps a recording of, whoever's it is, to compare one with."""

    def __init__(self, spans: Iterable[Span]) -> None:
        self._by_family: dict[SportFamily, list[Span]] = {}
        for span in spans:
            self._by_family.setdefault(family_of(span), []).append(span)

    def _others(self, span: Span) -> list[Span]:
        return [other for other in self._by_family.get(family_of(span), ()) if other != span]

    def is_long(self, span: Span) -> bool:
        """Longer than nine in ten of this person's own, or simply long while there are few."""
        family, others = family_of(span), self._others(span)
        if len(others) < rules.ENOUGH_HISTORY:
            return span.metres >= rules.LONG_WITHOUT_HISTORY_M.get(family, float("inf"))
        return _beats(span.metres, [other.metres for other in others])

    def length_rank(self, span: Span) -> float | None:
        """The share of this person's own that are shorter, one as long counting for half.

        None while there are too few to say.
        """
        others = self._others(span)
        if len(others) < rules.ENOUGH_HISTORY:
            return None
        shorter = sum(1 for other in others if other.metres < span.metres)
        as_long = sum(1 for other in others if other.metres == span.metres)
        return (shorter + as_long / 2) / len(others)

    def is_very_long(self, span: Span) -> bool:
        """One of the longest this person ever did."""
        enough = len(self._others(span)) >= rules.ENOUGH_FOR_VERY_LONG
        return enough and (self.length_rank(span) or 0.0) >= rules.VERY_LONG_SHARE

    def is_high(self, span: Span) -> bool:
        if span.climb is None or span.climb < rules.HIGH_CLIMB_M:
            return False
        others = [other.climb for other in self._others(span) if other.climb is not None]
        return len(others) < rules.ENOUGH_HISTORY or _beats(span.climb, others)

    def is_new_place(self, span: Span, *, before: float) -> bool:
        """Whether nothing recorded before the film came anywhere near."""
        return not any(
            apart(here, there) < rules.NEW_PLACE_M
            for spans in self._by_family.values()
            for other in spans
            if other.end < before
            for there in (other.origin, other.finish, other.farthest)
            for here in (span.origin, span.farthest)
        )

    def is_routine(self, span: Span) -> bool:
        """A commute, or the same route done again and again."""
        if span.detail == "commuting":
            return True
        same = sum(1 for other in self._others(span) if _same_route(span, other))
        return same >= rules.ROUTINE_TIMES


def _beats(value: float, others: Sequence[float]) -> bool:
    return sum(1 for other in others if other < value) >= rules.LONG_SHARE * len(others)


def _same_route(one: Span, other: Span) -> bool:
    """The same way there, or the same way back."""
    if abs(one.metres - other.metres) > rules.ROUTINE_LENGTH_SHARE * one.metres:
        return False
    if (
        apart(one.farthest, other.farthest) > 2 * rules.ROUTINE_PLACE_M
        and apart(one.farthest, other.origin) > 2 * rules.ROUTINE_PLACE_M
    ):
        return False
    ways = ((one.origin, one.finish), (one.finish, one.origin))
    return any(
        apart(start, other.origin) <= rules.ROUTINE_PLACE_M
        and apart(end, other.finish) <= rules.ROUTINE_PLACE_M
        for start, end in ways
    )
