"""J and L cuts: where a video's sound leads or trails its picture at a join (#2474).

Editors rarely switch sound and picture on the same frame. In a J cut the next video's
sound starts before its picture, so a sentence that opens it is heard from its first
word; in an L cut the outgoing video's sound carries over the new picture, so a line
that ends it is heard to its last. The picture never moves: only where the sound
changes hands does, and the film keeps its length to the sample.

Only two videos split their sound, and only when the speech the cut heard asks for it:
a J when the incoming video opens on speech, an L when the outgoing one ends on it.
Neither ever cuts a word of the clip that gives way, and neither touches a still, a
card or a video whose own sound is music. Every other join plays its sound with its
picture, as before, with a short ramp on a cut so the two sounds don't click.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from immich_memories.processing.join_policy import DIP, overlap_seconds

SAMPLE_RATE = 48_000
# How far a split moves the sound: long enough to hear, short enough to stay with the picture.
SPLIT_SHORTEST = 0.3
SPLIT_USUAL = 0.5
SPLIT_LONGEST = 0.7
# The two sounds blend over this where a split meets a cut, equal power.
SPLIT_BLEND = 0.1
# A plain cut ramps each sound out and in over this, so the splice doesn't click.
CUT_RAMP = 0.01
# Sound kept beyond a video's window, either side, for a split to read.
MARGIN_SECONDS = SPLIT_LONGEST + SPLIT_BLEND
# Speech this close to an edge runs to it.
_EDGE = 0.5
# A word the split stops short of keeps this much room.
_GUARD = 0.05
# A clip that gives way keeps at least this much of its own sound.
_OWN_SOUND = 1.0
# Past the end of a word, the trailing sound runs this much longer.
_AFTER_WORD = 0.1


@dataclass(frozen=True)
class ClipSound:
    """What a split reads about one clip's sound, on its picture's clock (0 is its first frame).

    `before` and `after` are seconds of the clip's own sound that exist beyond its
    picture; `speech` may reach into them. Only a clip with `splits` set (a video
    whose sound is its own and not music) takes part in a split.
    """

    length: float
    before: float = 0.0
    after: float = 0.0
    speech: tuple[tuple[float, float], ...] = ()
    splits: bool = False


@dataclass(frozen=True)
class SoundJoin:
    """How two neighbouring sounds meet: an overlap in samples, its curve, and the split.

    `offset` is in seconds: positive trails the outgoing sound over the next picture
    (an L cut), negative leads the incoming sound under the last one (a J cut).
    """

    overlap: int
    curve: str = "tri"
    offset: float = 0.0


def _blend_share(kind: str, offset: float, fade_seconds: float) -> float:
    """Seconds each side adds for the sounds to blend where the pictures do not."""
    if offset == 0.0 or overlap_seconds(kind, fade_seconds) > 0:
        return 0.0
    return SPLIT_BLEND / 2


def _opening_speech(sound: ClipSound) -> tuple[float, float] | None:
    return next((heard for heard in sound.speech if heard[1] > 0), None)


def _closing_speech(sound: ClipSound) -> tuple[float, float] | None:
    return next((heard for heard in reversed(sound.speech) if heard[0] < sound.length), None)


def _reach(speech_edge: float, inside: bool) -> float:
    """How far a split goes to take in a word that starts or ends `speech_edge` past the cut."""
    if not inside:
        return SPLIT_USUAL
    return min(max(speech_edge + _AFTER_WORD, SPLIT_SHORTEST), SPLIT_LONGEST)


def _j_lead(before: ClipSound, after: ClipSound, blend: float, given: float) -> float:
    """How early the incoming video's sound may start, or 0.0 when it should not."""
    opening = _opening_speech(after)
    if opening is None or opening[0] >= _EDGE:
        return 0.0
    closing = _closing_speech(before)
    last_word = closing[1] if closing else 0.0
    # A word heard before the one that opens the picture: the lead starts after it ends.
    earlier = max((end for _, end in after.speech if end <= 0), default=-after.before)
    lead = min(
        _reach(-opening[0], opening[0] < 0),
        after.before - blend,
        -earlier - blend - _GUARD,
        before.length - last_word - blend - _GUARD,
        before.length - given - _OWN_SOUND + blend,
    )
    return lead if lead >= SPLIT_SHORTEST else 0.0


def _l_trail(before: ClipSound, after: ClipSound, blend: float) -> float:
    """How long the outgoing video's sound may run on, or 0.0 when it should not."""
    closing = _closing_speech(before)
    if closing is None or closing[1] <= before.length - _EDGE:
        return 0.0
    opening = _opening_speech(after)
    first_word = opening[0] if opening else after.length
    # A word heard after the one that closes the picture: the trail stops before it.
    later = min(
        (start for start, _ in before.speech if start >= before.length),
        default=before.length + before.after,
    )
    trail = min(
        _reach(closing[1] - before.length, closing[1] > before.length),
        before.after - blend,
        later - before.length - blend - _GUARD,
        first_word - blend - _GUARD,
        after.length - _OWN_SOUND + blend,
    )
    return trail if trail >= SPLIT_SHORTEST else 0.0


def split_offsets(
    sounds: Sequence[ClipSound], transitions: Sequence[str], fade_seconds: float
) -> list[float]:
    """The split at every join, in seconds: + trails the outgoing sound, - leads the incoming.

    A J is tried before an L; a join where both clips talk across it keeps its sound
    with its picture, since either split would cut one of them off mid-word.
    """
    offsets: list[float] = []
    given = 0.0  # seconds of its own sound the clip before this join already gave away
    for index, kind in enumerate(transitions):
        before, after = sounds[index], sounds[index + 1]
        offset = 0.0
        if kind != DIP and before.splits and after.splits:
            blend = _blend_share(kind, 1.0, fade_seconds)
            lead = _j_lead(before, after, blend, given)
            offset = -lead if lead else _l_trail(before, after, blend)
        offsets.append(round(offset * SAMPLE_RATE) / SAMPLE_RATE)
        given = max(0.0, offset - _blend_share(kind, offset, fade_seconds))
    return offsets


def sound_joins(
    transitions: Sequence[str], offsets: Sequence[float], fade_seconds: float
) -> list[SoundJoin]:
    """How each join's two sounds meet: the picture's overlap, or a blend where a split meets a cut."""
    joins = []
    for kind, offset in zip(transitions, offsets, strict=True):
        overlap = overlap_seconds(kind, fade_seconds)
        if overlap > 0:
            joins.append(SoundJoin(round(overlap * SAMPLE_RATE), "tri", offset))
        elif offset:
            joins.append(SoundJoin(round(SPLIT_BLEND * SAMPLE_RATE), "qsin", offset))
        else:
            joins.append(SoundJoin(0))
    return joins


def sound_reach(
    transitions: Sequence[str], offsets: Sequence[float], fade_seconds: float, count: int
) -> list[tuple[int, int]]:
    """Samples each clip's sound starts before its picture and ends after it (negative: inside).

    What one join adds to the clip on one side it takes from the clip on the other,
    beyond the blend both share, so the film's sound keeps its picture's length.
    """
    reach = [[0, 0] for _ in range(count)]
    for index, (kind, offset) in enumerate(zip(transitions, offsets, strict=True)):
        shift = round(offset * SAMPLE_RATE)
        blend = round(_blend_share(kind, offset, fade_seconds) * SAMPLE_RATE)
        reach[index][1] = shift + blend
        reach[index + 1][0] = -shift + blend
    return [(head, tail) for head, tail in reach]


def describe_splits(
    offsets: Sequence[float],
    lengths: Sequence[float] = (),
    transitions: Sequence[str] = (),
    fade_seconds: float = 0.0,
) -> str:
    """'2 J, 1 L, 14 with their picture', and with the clips, where each split is in the film."""
    leads = sum(1 for offset in offsets if offset < 0)
    trails = sum(1 for offset in offsets if offset > 0)
    summary = f"{leads} J, {trails} L, {len(offsets) - leads - trails} with their picture"
    if not lengths:
        return summary
    where = [
        f"{'J' if offset < 0 else 'L'} {abs(offset):.2f} s at {int(at // 60)}:{at % 60:04.1f}"
        for offset, at in zip(offsets, join_times(lengths, transitions, fade_seconds), strict=True)
        if offset
    ]
    return f"{summary}: {', '.join(where)}" if where else summary


def join_times(
    lengths: Sequence[float], transitions: Sequence[str], fade_seconds: float
) -> list[float]:
    """Seconds into the film of each join: the middle of its overlap, or its cut."""
    times, start = [], 0.0
    for length, kind in zip(lengths, transitions, strict=False):
        overlap = overlap_seconds(kind, fade_seconds)
        times.append(start + length - overlap / 2)
        start += length - overlap
    return times
