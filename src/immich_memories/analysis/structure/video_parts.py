"""Which part of a video plays at a given length: asked again whenever the length changes.

The part is chosen for the length the plan asked for (`clips.video_windows`), and its sentences
are finished around it (`clips.speech`), which can make it longer. A trim that then only moved the
end could throw away the moment the video was kept for: half a second off a clip that ends on a
splash took the whole splash (#3430). `VideoParts` answers for every shorter length, from inside
the part the video already has.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field

from immich_memories.analysis.clips.budget import hold_floor
from immich_memories.analysis.clips.video_windows import LAST_CUT, LastCut
from immich_memories.analysis.clips.window_placing import INSIDE
from immich_memories.speech.cuts import minimum_duration, safe_end

Resolver = Callable[[list[dict]], list[dict]]
# What one turn of the trim asks a shot for.
SHAVE_SECONDS = 0.5
# The finest interval the timeline keeps: durations are recorded to the microsecond.
TIMELINE_SECONDS = 1e-6
_PLACED = ("start_time", "end_time", "seconds", "speech_regions")


def interval(carrier: dict) -> dict:
    """What a shot plays: its length, and its place in its own recording if it has one."""
    return {k: carrier[k] for k in _PLACED if k in carrier}


def play(carrier: dict, part: dict) -> None:
    """Give the shot this whole interval, in place."""
    for key in _PLACED:
        carrier.pop(key, None)
    carrier.update(part)


@dataclass(frozen=True)
class Gave:
    """One turn of the trim: what a shot played before it and after it."""

    asset_id: str
    before: dict
    after: dict


@dataclass
class VideoParts:
    """The videos whose part the app chooses, and the two steps that choose it.

    A video with an interval the owner set is not in ``movable``: its start stays.
    """

    movable: frozenset[str] = frozenset()
    windows: Resolver | None = None
    speech: Resolver | None = None
    # What the film's plan asked each video for, before its sentences made it longer.
    asked: Mapping[str, float] = field(default_factory=dict)
    _inside: dict[tuple[str, float, float, float], dict | None] = field(default_factory=dict)

    def placed_again(self, carrier: dict, hold: float, last_cut: LastCut) -> dict | None:
        """A shorter complete moment from anywhere in this video, or None when it holds none."""
        placed = self._window(carrier, hold, {LAST_CUT: last_cut})
        if placed is None:
            return None
        if self.speech is not None:
            [placed] = self.speech([placed])
        return interval(placed)

    def shorter(self, carrier: dict, hold: float) -> dict | None:
        """What ``hold`` seconds leave of the part this video plays (`choose_inside`).

        None when the app did not choose that part, could not read what the video shows, or
        finds no whole sentence in it that is long enough for a shot.
        """
        if "start_time" not in carrier:
            return None
        start, seconds = carrier["start_time"], carrier["seconds"]
        asked = carrier["asset_id"], start, seconds, hold
        if asked not in self._inside:
            regions = carrier.get("speech_regions", ())
            placed = self._window(carrier, hold, {INSIDE: LastCut(start, seconds, regions)})
            self._inside[asked] = placed and interval(placed)
        return self._inside[asked]

    def closer(self, carrier: dict, part: dict) -> bool:
        """Whether this shorter part is closer to the length the plan asked for: finishing its
        sentences had made the shot longer."""
        now, then = carrier["seconds"], part["seconds"]
        asked = self.asked.get(carrier["asset_id"], now)
        return abs(now - asked) - abs(then - asked) > TIMELINE_SECONDS

    def _window(self, carrier: dict, hold: float, among: dict[str, LastCut]) -> dict | None:
        if (
            self.windows is None
            or carrier["kind"] != "video"
            or carrier["asset_id"] not in self.movable
        ):
            return None
        unplaced = {k: v for k, v in carrier.items() if k not in _PLACED}
        [placed] = self.windows([unplaced | {"seconds": hold} | among])
        return (
            {k: v for k, v in placed.items() if k not in among} if "start_time" in placed else None
        )


def _spoken_seconds(carrier: dict) -> float:
    """From the first word a shot plays to its last."""
    start, end = carrier["start_time"], carrier["start_time"] + carrier["seconds"]
    heard = [(a, b) for a, b in carrier.get("speech_regions", ()) if a < end and b > start]
    if not heard:
        return carrier["seconds"]
    return min(end, max(b for _, b in heard)) - max(start, min(a for a, _ in heard))


def shorter_parts(carrier: dict, floor_for_stills: float, parts: VideoParts) -> Iterator[dict]:
    """The shorter intervals a shot could play next, the one to prefer first.

    A video whose part the app chooses gives some of that part (`_from_inside`). Everything else
    keeps its start and ends at the nearest pause, after the sentence the new end falls in when
    that is shorter. That is also a video's last resort, so a shot can always get down to its
    shortest hold.
    """
    seconds = carrier["seconds"]
    lowest = hold_floor(carrier, floor_for_stills)
    yield from _from_inside(carrier, lowest, parts)
    floor = minimum_duration(carrier, lowest)
    if seconds <= floor:
        return
    ask, start = max(floor, seconds - SHAVE_SECONDS), carrier.get("start_time", 0.0)
    for finish in (True, False):
        # One utterance can hold every cut point in a carrier: the shave it leaves room for is
        # finer than the timeline records, so the carrier would stay movable and be offered the
        # same non-move forever. It is done moving; the overshoot goes to the timing trim.
        shorter = safe_end(carrier, ask, expand=finish) - start
        if seconds - shorter >= TIMELINE_SECONDS:
            yield {"seconds": shorter}
            return


def _from_inside(carrier: dict, lowest: float, parts: VideoParts) -> Iterator[dict]:
    """The part a video plays with half a second less, then with less still.

    When half a second already takes a sentence, the quiet around them all is offered first.
    """
    seconds = carrier["seconds"]
    asks = [max(lowest, seconds - SHAVE_SECONDS)] if seconds > lowest else []
    while asks and asks[-1] > lowest:
        asks.append(max(lowest, asks[-1] - SHAVE_SECONDS))
    offers = [part for ask in asks if (part := parts.shorter(carrier, ask))]
    if offers and seconds - offers[0]["seconds"] > SHAVE_SECONDS + TIMELINE_SECONDS:
        quiet = parts.shorter(carrier, _spoken_seconds(carrier))
        if quiet and quiet["seconds"] > offers[0]["seconds"]:
            offers.insert(0, quiet)
    for part in offers:
        if seconds - part["seconds"] > 2 * TIMELINE_SECONDS:
            yield part
