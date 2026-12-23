"""A story over its share of the time plays shorter cuts of its videos before anyone loses a shot.

A sentence is never cut, so a clip placed on a long one cannot be shaved, however far past its
share the clip takes its story. The film then went over its length and other stories lost shots
to pay for it. The same clip often holds a shorter complete sentence or gesture: this places
the video again with a shorter hold, through the rules that placed it the first time.

A shorter cut has to pay for something: while shaving the holds fits the film, or when the film
would lose as many shots either way, every clip keeps the cut it has.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from operator import itemgetter

from immich_memories.analysis.clips.budget import MIN_CARRIER_SECONDS
from immich_memories.analysis.clips.video_windows import LAST_CUT, LastCut
from immich_memories.analysis.selection.story_time import StoryTime, story_of
from immich_memories.analysis.selection.trim import shortest_holds

Resolver = Callable[[list[dict]], list[dict]]


def shorter_cuts(
    carriers: list[dict],
    unplaced: Mapping[str, dict],
    stories: StoryTime,
    windows: Resolver,
    speech: Resolver,
    *,
    content_budget: float,
    screen_seconds: Callable[[list[dict]], float],
    floor_for_stills: float,
    shots_kept: Callable[[list[dict]], int],
) -> list[dict]:
    """Place again, shorter, the videos of the stories furthest above their share.

    Only for a film no shave can fit, and each video once. ``unplaced`` holds the videos as they
    were before their windows were chosen; ``windows`` and ``speech`` are the resolvers that
    placed them. ``shots_kept`` says how many shots a cut has left once it is trimmed: the
    shorter cuts stand only when they save one.
    """
    cut = carriers.copy()
    if screen_seconds(_floors(cut, floor_for_stills)) <= content_budget + 1e-6:
        return cut
    asked: set[str] = set()
    while (over := screen_seconds(cut) - content_budget) > 1e-6:
        floors = _floors(cut, floor_for_stills)
        excess = stories.excess(floors)
        videos = _askable(cut, floors, excess, unplaced, asked)
        if not videos:
            break
        # The story's videos give evenly, the longest first.
        at, floor = max(videos, key=itemgetter(1))
        asset = cut[at]["asset_id"]
        asked.add(asset)
        give = min(over, excess[story_of(cut[at])]) / len(videos)
        for hold in dict.fromkeys((max(MIN_CARRIER_SECONDS, floor - give), MIN_CARRIER_SECONDS)):
            placed = _placed_again(cut[at], unplaced[asset], hold, floor, windows, speech)
            if placed is not None:
                cut[at] = placed
                break
    return cut if shots_kept(cut) > shots_kept(carriers) else carriers


def _floors(cut: list[dict], floor_for_stills: float) -> list[dict]:
    return shortest_holds(cut, MIN_CARRIER_SECONDS, floor_for_stills)


def _placed_again(
    current: dict, unplaced: dict, hold: float, floor: float, windows: Resolver, speech: Resolver
) -> dict | None:
    """The video on a shorter complete moment of its own, or None when it holds none."""
    last = LastCut(current.get("start_time", 0.0), floor, current.get("speech_regions", ()))
    [placed] = windows([unplaced | {"seconds": hold, LAST_CUT: last}])
    if "start_time" not in placed:
        return None
    [spoken] = speech([{k: v for k, v in placed.items() if k != LAST_CUT}])
    shortest = shortest_holds([spoken], MIN_CARRIER_SECONDS)[0]["seconds"]
    return spoken if shortest < floor - 1e-6 else None


def _askable(
    cut: Sequence[dict],
    floors: Sequence[dict],
    excess: Mapping[str, float],
    unplaced: Mapping[str, dict],
    asked: set[str],
) -> list[tuple[int, float]]:
    """The videos (place in the cut, shortest hold) of the furthest story that has any to ask."""
    videos: dict[str, list[tuple[int, float]]] = {}
    for at, (carrier, floor) in enumerate(zip(cut, floors, strict=True)):
        story = story_of(carrier)
        if (
            excess[story] > 0
            and carrier["asset_id"] in unplaced
            and carrier["asset_id"] not in asked
            and floor["seconds"] > MIN_CARRIER_SECONDS + 1e-6
        ):
            videos.setdefault(story, []).append((at, floor["seconds"]))
    return videos[max(videos, key=lambda story: excess[story])] if videos else []
