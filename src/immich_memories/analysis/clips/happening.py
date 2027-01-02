"""Which part of a video shows something: a movement of its own, people, or somebody's face.

One reading per half second answers two questions: which part plays, and how long it may go on
when the film has time left. The part a video plays for its sound, or its opening, stays unless
another one is clearly better, or it starts or ends in the middle of the biggest movement.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

from immich_memories.analysis.clips.video_windows import CLEAR_MARGIN

HALF_SECOND = 0.5
# Less movement than this, in % of the picture's width a second, is leaves and noise.
_HARDLY_MOVES = 1.0


class Moment(NamedTuple):
    """Half a second of a video: what moves by itself in it, and how large the faces and the people
    in view are, each added up."""

    second: float
    moves: float
    face: float
    people: float = 0.0


def shows_more(
    other: Sequence[Moment],
    than: Sequence[Moment],
    *,
    hold: float,
    known: bool = False,
    current_known: bool = False,
) -> bool:
    """Whether the best part of another video of a moment shows clearly more than the best of the
    one the film has, both read on one scale. A known face counts twice in either video."""
    if not other or not than:
        return False
    there = _Parts(other, hold, known=known, beside=than)
    here = _Parts(than, hold, known=current_known, beside=other)
    return there.best() > here.best() * CLEAR_MARGIN


def part_to_play(
    shown: Sequence[Moment],
    *,
    otherwise: float,
    hold: float,
    longest: float,
    duration: float,
    speech: Sequence[Sequence[float]],
    known: bool = False,
    obstructed: Sequence[float] = (),
) -> tuple[float, float] | None:
    """The start and the length of the part to play, None for a video nobody measured.

    ``otherwise`` is where the ``hold`` seconds start when no part stands out. They grow to ``longest``
    only while what comes next shows half as much as they do. ``known`` says that the video shows
    somebody the library knows: then faces count twice. A second with a finger over the lens
    (``obstructed``) counts half.
    """
    if not shown:
        return None
    part = _Parts(shown, hold, speech, known=known, obstructed=obstructed)
    start = otherwise
    last = min(duration, shown[-1].second + HALF_SECOND) - hold
    starts = [m.second for m in shown if m.second <= last + 1e-6]
    whole = [s for s in starts if not part.cuts_the_movement(s) and not part.cuts_a_voice(s)]
    if whole:
        best = max(whole, key=lambda s: (part.shows(s), -abs(s - otherwise)))
        enough = 1.0 if part.cuts_the_movement(otherwise) else CLEAR_MARGIN
        if part.shows(best) > part.shows(otherwise) * enough:
            start = best
    return part.while_it_shows(start, longest, duration)


class _Parts:
    def __init__(
        self,
        shown: Sequence[Moment],
        hold: float,
        speech: Sequence[Sequence[float]] = (),
        *,
        known: bool = False,
        obstructed: Sequence[float] = (),
        beside: Sequence[Moment] = (),
    ) -> None:
        self._hold, self._speech = hold, speech
        self._faces = {m.second for m in shown if m.face > 0}
        both = [*shown, *beside]
        most = max(*(m.moves for m in both), _HARDLY_MOVES)
        face, people = max(m.face for m in both) or 1.0, max(m.people for m in both) or 1.0
        weight = 2.0 if known else 1.0
        self._value = {
            m.second: m.moves / most + weight * m.face / face + m.people / people for m in shown
        }
        for second in self._value:
            if any(at <= second < at + 1 for at in obstructed):
                self._value[second] /= 2
        self._biggest = (
            _around_the_peak(shown) if max(m.moves for m in shown) >= _HARDLY_MOVES else None
        )

    def shows(self, start: float, seconds: float | None = None) -> float:
        end = start + (seconds or self._hold)
        inside = [v for t, v in self._value.items() if start <= t < end]
        return sum(inside) / len(inside) if inside else 0.0

    def best(self) -> float:
        last = max(self._value) + HALF_SECOND - self._hold
        return max(self.shows(start) for start in self._value if start <= max(0.0, last))

    def cuts_the_movement(self, start: float) -> bool:
        """A movement longer than the part has to be cut somewhere."""
        if self._biggest is None or self._biggest[1] - self._biggest[0] > self._hold:
            return False
        first, last = self._biggest
        return first < start < last or first < start + self._hold < last

    def cuts_a_voice(self, start: float) -> bool:
        """Whether the part opens inside a sentence of somebody in view. Its last sentence is
        finished later (`clips.speech`)."""
        return any(a < start < b and any(a <= t < b for t in self._faces) for a, b in self._speech)

    def while_it_shows(self, start: float, longest: float, duration: float) -> tuple[float, float]:
        end, enough = start + self._hold, self.shows(start) / 2
        while end - start < longest - 1e-6:
            step = min(HALF_SECOND, longest - (end - start))
            later = self.shows(end, step) if end + step <= duration + 1e-6 else 0.0
            before = start - step
            earlier = (
                self.shows(before, step)
                if before >= -1e-6 and not self.cuts_a_voice(before)
                else 0.0
            )
            best = max(later, earlier)
            if not best or best < enough:
                break
            if later >= earlier:
                end += step
            else:
                start = max(0.0, start - step)
        return start, end - start


def _around_the_peak(shown: Sequence[Moment]) -> tuple[float, float]:
    """The biggest movement: the time around the peak in which at least half of it moves."""
    at = max(range(len(shown)), key=lambda n: shown[n].moves)
    enough = shown[at].moves / 2
    first = last = at
    while first and shown[first - 1].moves >= enough:
        first -= 1
    while last + 1 < len(shown) and shown[last + 1].moves >= enough:
        last += 1
    return shown[first].second, shown[last].second + HALF_SECOND
