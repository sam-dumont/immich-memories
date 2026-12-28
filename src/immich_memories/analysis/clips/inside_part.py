"""What stays of a video's part when its shot gets shorter: whole sentences, and its best moment.

The speech cuts keep an exchange in one piece, up to twelve seconds of it (`clips.speech`). A plan
that asked for four has to be able to part it, between two of its sentences and never inside one.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from operator import itemgetter

from immich_memories.analysis.clips.budget import LONGEST_EXCHANGE_SECONDS
from immich_memories.analysis.clips.video_windows import (
    STEP_SECONDS,
    Facts,
    LastCut,
    choose_window,
)

Spans = Sequence[Sequence[float]]

# Two cut points this close are one: what adding seconds up rounds away.
_SAME = 1e-6


@dataclass(frozen=True)
class InsideCut:
    """A shorter cut from inside a part, and the speech its ends were kept clear of."""

    start: float
    seconds: float
    speech: Spans


def choose_inside(
    facts: Facts, part: LastCut, *, hold: float, shortest: float, sentences: Spans = ()
) -> InsideCut | None:
    """What ``hold`` seconds leave of ``part``: a run of whole sentences and the quiet around them.

    It keeps the recording's loudest moment where a run that short can, then an exchange
    (`LastCut.sentences`) in one piece, then the most of what `choose_window` would show of the
    part. ``sentences`` are the single utterances an exchange may be parted between. It is longer
    than asked only when every run that fits is under ``shortest``: then it is one sentence.
    """
    first, last = part.start, part.start + part.seconds
    exchanges = _heard_in(part.sentences, first, last)
    lines = _heard_in(sentences, first, last) or exchanges
    wanted = _best_window(facts, part, hold, lines)
    loudest = max(facts.loudness, key=itemgetter(1))[0] if facts.loudness else None

    def keeps(run: tuple[float, float]) -> tuple[bool, bool, float, float]:
        start, end = run
        shared = min(end, wanted + hold) - max(start, wanted)
        loud = loudest is not None and start <= loudest < end
        return loud, _parts_none(run, exchanges), round(shared, 6), -start

    runs = _runs(part, hold, lines, wanted)
    fitting = [run for run in runs if run[1] - run[0] >= shortest - _SAME]
    single = [line for line in lines if _inside(line, first, last) and _length(line) >= shortest]
    if not fitting and not single:
        return None
    start, end = max(fitting, key=keeps) if fitting else min(single, key=_length)
    whole = _parts_none((start, end), exchanges)
    return InsideCut(start, end - start, part.sentences if whole else sentences)


def _best_window(facts: Facts, part: LastCut, hold: float, lines) -> float:
    """Where `choose_window` would start if the part were the whole recording."""
    first, last = part.start, part.start + part.seconds

    def inside(readings) -> list[tuple[float, float]]:
        return [(t - first, value) for t, value in readings if first <= t < last]

    return first + choose_window(
        inside(facts.activity),
        duration=part.seconds,
        hold=hold,
        speech=[(max(a, first) - first, min(b, last) - first) for a, b in lines],
        loudness=inside(facts.loudness),
        obstructed=[t - first for t in facts.obstructed if first <= t < last],
    )


def _runs(part: LastCut, hold: float, lines, wanted: float) -> list[tuple[float, float]]:
    """Every cut of up to ``hold`` seconds that neither starts nor ends inside a sentence."""
    first, last = part.start, part.start + part.seconds
    grid = [first + i * STEP_SECONDS for i in range(int(part.seconds / STEP_SECONDS) + 1)]
    edges = [edge for line in lines for edge in line if first <= edge <= last]
    return [
        (start, _last_pause(start, min(last, start + hold), lines))
        for start in {wanted, *grid, *edges}
        if not _falls_in(start, lines)
    ]


def _last_pause(start: float, end: float, lines) -> float:
    """The end, moved back out of the sentence it falls in; one it all but finishes is whole."""
    for left, right in lines:
        if left < end < right:
            return right if right - end < _SAME else max(start, left)
    return end


def _heard_in(regions: Spans, first: float, last: float) -> list[tuple[float, float]]:
    """The sentences heard in a part; a longer stretch of sound is no sentence."""
    return [
        (left, right)
        for left, right in regions
        if right - left <= LONGEST_EXCHANGE_SECONDS and right > first and left < last
    ]


def _parts_none(run: tuple[float, float], exchanges) -> bool:
    return not any(_falls_in(edge, exchanges) for edge in run)


def _falls_in(second: float, lines: Iterable[tuple[float, float]]) -> bool:
    return any(left < second < right for left, right in lines)


def _inside(line: tuple[float, float], first: float, last: float) -> bool:
    return first <= line[0] and line[1] <= last


def _length(line: tuple[float, float]) -> float:
    return line[1] - line[0]
