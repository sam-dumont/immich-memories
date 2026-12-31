"""One outing, from one recording or several, against everything else the folder holds."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import StrEnum

from immich_memories.tracks import rules
from immich_memories.tracks.activity import kind_of_travel
from immich_memories.tracks.files import Place, Span, TrackFile
from immich_memories.tracks.line import metres_between
from immich_memories.tracks.measuring import together
from immich_memories.tracks.rules import SportFamily


class Special(StrEnum):
    """What makes one day's route stand out, for a film to vary what it shows."""

    EVENT = "event"
    LONG_FOR_THEM = "long_for_them"
    HIGH_FOR_THEM = "high_for_them"
    LONGEST = "longest_of_the_film"
    HIGHEST = "highest_of_the_film"
    MOST_PICTURES = "most_pictures"
    # Only in cuts of before.
    NEW_PLACE = "new_place"
    MOVED_ON = "moved_on"


def family_of(span: Span) -> SportFamily:
    """How somebody moved: what the file says, unless the speed rules it out."""
    return kind_of_travel((span.sport, span.detail), speed_of(span))


def speed_of(span: Span) -> float:
    """Kilometres an hour, without the stops where the device knows them."""
    return span.metres / max(span.timer or span.seconds, 1.0) * 3.6


def apart(one: Place, other: Place) -> float:
    """Metres between two stored places."""
    return float(metres_between(*one, *other))


def is_break(pause: float, stopped: Place, went_on: Place) -> bool:
    """Whether a recording that stops here and one that starts there have a break between them:
    not long, and about in the same place."""
    return pause <= rules.SAME_OUTING_S and apart(stopped, went_on) <= rules.SAME_OUTING_M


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
            pause >= -rules.SAME_OUTING_OVERLAP_S
            and is_break(pause, self.span.finish, after.origin)
            and after.end - self.span.start <= rules.SAME_OUTING_MOST_S
            and family_of(after) is family_of(self.span)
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
