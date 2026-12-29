"""The soundtrack of a film from its own videos: the music recorded there, from start to end.

Each video keeps its own sound at its own moment. Its recording then plays on under the photos
after it, past the part the picture shows, until the next video starts. Photos taken closer to
a recording the film doesn't show, a band nobody filmed for long, get that one. Before the first
video the film opens on another recording of that time.

Everything here is planned from times; `recorded_mix` cuts and joins the sound itself.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from immich_memories.audio.clip_sound import Gap

# How much of the film may play music it has played before. A judgement: no measured film lies
# near it.
REPEATED_SHARE = 0.25
_FRAME = 0.05
# A photo taken this close to what plays is of the same performance: the music goes on. One set
# lasts longer; the next group on the stage may already be there, and is heard at its own video.
SAME_PERFORMANCE_SECONDS = 15 * 60
# Applause or a shout this short is part of the recording: it plays on.
_PAUSE_SECONDS = 1.5
# Two recordings are heard together this long: enough to hide the cut, too short to clash.
CROSS_SECONDS = 0.3


@dataclass(frozen=True)
class Recording:
    """Something filmed at the event: when it starts, in seconds, and where it has music."""

    name: str
    taken: float
    music: tuple[Gap, ...]

    @property
    def seconds(self) -> float:
        return sum(end - start for start, end in self.music)


@dataclass(frozen=True)
class FilmShot:
    """A shot of the film and how long it holds. A video is shown from ``shows_from`` on."""

    name: str
    taken: float
    seconds: float
    shows_from: float | None = None


@dataclass(frozen=True)
class Piece:
    """Seconds of a recording, from ``source`` on."""

    recording: str
    source: float
    seconds: float


@dataclass
class _Tape:
    """The music of the recordings the film has not played yet."""

    recordings: dict[str, Recording]
    left: dict[str, list[Gap]]
    may_repeat: float
    pieces: list[Piece] = field(default_factory=list)

    def take(self, name: str, source: float, seconds: float) -> None:
        last = self.pieces[-1] if self.pieces else None
        if last and last.recording == name and abs(last.source + last.seconds - source) < 1e-6:
            self.pieces[-1] = replace(last, seconds=last.seconds + seconds)
        else:
            self.pieces.append(Piece(name, source, seconds))
        self.spend(name, source, source + seconds)

    def spend(self, name: str, start: float, end: float) -> None:
        parts = (((a, min(b, start)), (max(a, end), b)) for a, b in self.left.get(name, ()))
        self.left[name] = [(a, b) for pair in parts for a, b in pair if b - a > 1e-6]

    def goes_on(self, name: str, reached: float, seconds: float) -> bool:
        """Whether what plays has so much left, over no more than a short pause in the music."""
        return any(
            start - reached <= _PAUSE_SECONDS and end - reached >= seconds
            for start, end in self.left.get(name, ())
            if end > reached
        )

    def place(self, name: str, seconds: float, run: float) -> float | None:
        """Where a recording is taken up for a photo, with room for the ``run`` it opens.

        As late in it as that run allows: what comes right after a video stays with its video.
        """
        rooms = [(a, b) for a, b in self.left.get(name, ()) if b - a >= seconds]
        if not rooms:
            return None
        start, end = next((r for r in reversed(rooms) if r[1] - r[0] >= run), rooms[-1])
        return max(start, end - run - CROSS_SECONDS)


def lay_out_recordings(
    shots: Sequence[FilmShot],
    recordings: Sequence[Recording],
    repeated_share: float = REPEATED_SHARE,
) -> list[Piece] | None:
    """What plays when, over the whole film; None when the recordings can't carry it.

    At most ``repeated_share`` of the film plays music it has played before.
    """
    known = {recording.name: recording for recording in recordings if recording.music}
    length = sum(shot.seconds for shot in shots)
    tape = _Tape(known, {n: list(r.music) for n, r in known.items()}, length * repeated_share)
    # What a video shows is heard with it, so no photo before it gives that away.
    for shot in shots:
        if shot.shows_from is not None:
            tape.spend(shot.name, shot.shows_from, shot.shows_from + shot.seconds)
    playing, reached = "", 0.0
    for index, shot in enumerate(shots):
        if shot.shows_from is not None:
            playing, start = shot.name, shot.shows_from
        else:
            found = _under(tape, shots, index, playing, reached)
            if found is None:
                return None
            playing, start = found
        tape.take(playing, start, shot.seconds)
        reached = start + shot.seconds
    return tape.pieces


def _under(
    tape: _Tape, shots: Sequence[FilmShot], index: int, playing: str, reached: float
) -> tuple[str, float] | None:
    """The recording under a photo, and the second of it: what plays goes on where it can."""
    shot, rest = shots[index], shots[index:]
    video = next((at for at, each in enumerate(rest) if each.shows_from is not None), len(rest))
    coming = rest[video].name if video < len(rest) else None
    run = sum(each.seconds for each in rest[:video])
    nearest = sorted(tape.recordings.values(), key=lambda each: abs(each.taken - shot.taken))
    # The next video's own recording comes last: it is about to be heard.
    names = [each.name for each in nearest if each.name != coming]
    if tape.goes_on(playing, reached, shot.seconds) and (
        names[0] == playing or _same_performance(tape.recordings[playing], shot)
    ):
        return playing, reached
    for name in (*names, *([coming] if coming in tape.recordings else [])):
        if name == playing and tape.goes_on(name, reached, shot.seconds):
            return name, reached
        start = tape.place(name, shot.seconds, run)
        if start is not None:
            return name, start
    return _again(tape, shot, names)


def _same_performance(recording: Recording, shot: FilmShot) -> bool:
    return abs(recording.taken - shot.taken) <= SAME_PERFORMANCE_SECONDS


def far_from_music(
    shots: Sequence[FilmShot], recordings: Sequence[Recording]
) -> list[tuple[float, float]]:
    """When each photo was taken that no recording is close to, and how far its nearest is."""
    alone = []
    for index, shot in enumerate(shots):
        if shot.shows_from is not None:
            continue
        coming = next((each.name for each in shots[index:] if each.shows_from is not None), None)
        away = [abs(r.taken - shot.taken) for r in recordings if r.music and r.name != coming]
        if (nearest := min(away, default=float("inf"))) > SAME_PERFORMANCE_SECONDS:
            alone.append((shot.taken, nearest))
    return alone


def _again(tape: _Tape, shot: FilmShot, others: Sequence[str]) -> tuple[str, float] | None:
    """Music the film has played before, within the share of the film that may."""
    if tape.may_repeat < shot.seconds:
        return None
    for name in others:
        for start, end in tape.recordings[name].music:
            if end - start >= shot.seconds:
                tape.may_repeat -= shot.seconds
                return name, start
    return None


def film_shots(
    shown: Mapping[str, tuple[float, float]],
    taken: Mapping[str, float],
    videos: Mapping[str, float],
    seconds: float,
) -> list[FilmShot]:
    """The film as shots end to end, from its first frame to its last.

    ``shown`` has the start and length of each shot, ``taken`` when each was taken and ``videos``
    the second each video is shown from. Cards, the title and the ending belong to the shot
    beside them: a video's sound runs on under the card after it.
    """
    starts: dict[float, list[str]] = {}
    for name, (start, _) in shown.items():
        starts.setdefault(round(start, 3), []).append(name)
    ordered = sorted(starts)
    if not ordered:
        return []
    shots = []
    first = starts[ordered[0]][0]
    if ordered[0] > _FRAME:
        shots.append(FilmShot(f"before {first}", taken[first], ordered[0]))
    for start, end in zip(ordered, [*ordered[1:], seconds], strict=True):
        # Shots on one shared screen: the one that moves is the one that is heard.
        names = starts[start]
        name = next((each for each in names if each in videos), names[0])
        held = end - start
        if name in videos:
            held = min(held, shown[name][1])
            shots.append(FilmShot(name, taken[name], held, shows_from=videos[name]))
        if (rest := end - start - held) > _FRAME or name not in videos:
            shots.append(FilmShot(name, taken[name], rest if name in videos else held))
    return shots
