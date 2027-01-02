"""Where a film's biggest moment, chapter cards and long videos fall in its song.

The saved plan says which story each picture carries and when it was taken. The biggest moment is
the story with the most screen time or, where one story is most of the film (a trip), the day with
the most. Only moments that open while the song is heard count: under a clip with music of its own
the song steps aside. The biggest has to lead the next one clearly. The calm before it is the run
of stills with no music of their own and no crowd that ends where it starts. Chapters and long
videos can have quiet parts even in a film without a biggest moment.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from itertools import accumulate
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Any

from immich_memories.audio.film_mood import GROUP_FACES, read_plan
from immich_memories.audio.score_shape import FilmShape

if TYPE_CHECKING:
    from immich_memories.processing.timeline_preview import PlannedLayout

logger = logging.getLogger(__name__)

# More of the film than this is the film itself, not a moment in it.
_MOMENT_SHARE = 0.5
# How much more screen time than the next one makes a moment the biggest.
_CLEAR_LEAD = 1.25
# A shorter quiet part is a hiccup in the song; a longer one, or more than this share of the
# film, takes it over.
_MIN_QUIET_SECONDS = 6.0
_MAX_QUIET_SECONDS = 20.0
_MAX_QUIET_SHARE = 0.2


def _carried(plan: Mapping[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    """Picture -> the story it carries, and picture -> the day it was taken."""
    stories: dict[str, str] = {}
    days: dict[str, str] = {}
    for row in plan.get("carriers") or ():
        if not isinstance(row, Mapping):
            continue
        asset_id = str(row.get("asset_id"))
        if story := row.get("story_episode"):
            stories[asset_id] = str(story)
        if taken := row.get("taken"):
            days[asset_id] = str(taken)[:10]
    return stories, days


def _with_music(plan: Mapping[str, Any]) -> set[str]:
    """The pictures whose own sound is music; the clips of a film not yet drawn don't say."""
    return {
        str(row.get("asset_id"))
        for row in plan.get("carriers") or ()
        if isinstance(row, Mapping) and row.get("has_music")
    }


def song_is_heard(clips: Sequence[Any], with_music: set[str]) -> bool:
    """Whether the film's song plays all through this stretch, never stepping aside for a clip."""
    return not any(clip.has_music or clip.asset_id in with_music for clip in clips)


def _calm_before(clips: Sequence[Any], with_music: set[str]) -> int:
    """Where the run of calm shots that ends ``clips`` starts."""
    start = len(clips)
    for clip in reversed(clips):
        crowd = len(clip.known_faces.faces) >= GROUP_FACES
        if not clip.is_photo or crowd or not song_is_heard([clip], with_music):
            break
        start -= 1
    return start


def _screen_time(
    clips: Sequence[Any], group_of: Mapping[str, str]
) -> tuple[dict[str, int], dict[str, float]]:
    """The clip each story (or day) opens on, and the seconds it has the screen."""
    starts: dict[str, int] = {}
    screen: dict[str, float] = defaultdict(float)
    for index, clip in enumerate(clips):
        # A group of pictures is one clip that stands for several shots of the cut.
        shots = clip.instead or (clip,)
        for shot in shots:
            if group := group_of.get(shot.asset_id):
                starts.setdefault(group, index)
                screen[group] += clip.duration / len(shots)
    return starts, screen


def _moment_start(clips: Sequence[Any], plan: Mapping[str, Any]) -> int | None:
    """The index of the shot that opens the biggest moment, or None for a film without one."""
    total = sum(clip.duration for clip in clips)
    with_music = _with_music(plan)
    for group_of in _carried(plan):
        starts, screen = _screen_time(clips, group_of)
        ranked = sorted(screen, key=lambda group: screen[group], reverse=True)
        if not ranked or screen[ranked[0]] > total * _MOMENT_SHARE:
            continue  # one story is most of the film: its days tell the moments apart
        heard = [group for group in ranked if song_is_heard([clips[starts[group]]], with_music)]
        if not heard:
            return None
        runner_up = screen[heard[1]] if len(heard) > 1 else 0.0
        return starts[heard[0]] if screen[heard[0]] >= runner_up * _CLEAR_LEAD else None
    return None


def biggest_moment(clips: Sequence[Any], attempt: Path | None) -> str | None:
    """The asset id of the shot that opens the film's biggest moment, or None."""
    clips = [clip for clip in clips if not clip.is_title_screen]
    start = _moment_start(clips, read_plan(attempt) or {})
    return None if start is None else clips[start].asset_id


def _video_stretches(
    clips: Sequence[Any], with_music: set[str], join: Callable[[int], float], limit: float
) -> tuple[tuple[float, float], ...]:
    """The last part of each long, single video where the song can step back."""
    minimum = max(2 * median(clip.duration for clip in clips), _MIN_QUIET_SECONDS)
    stretches = []
    for index, clip in enumerate(clips):
        if clip.duration < minimum or clip.is_photo or clip.cells or clip.moments is not None:
            continue
        if song_is_heard([clip], with_music):
            end = join(index) + clip.duration
            stretches.append((end - min(clip.duration, limit), end))
    return tuple(stretches)


def read_film_shape(
    clips: Sequence[Any],
    attempt: Path | None,
    film_seconds: float | None,
    *,
    title_seconds: float = 0.0,
    ending_seconds: float = 0.0,
    layout: PlannedLayout | None = None,
) -> FilmShape | None:
    """What the film asks of its song, or None when it should simply play through.

    Title cards among ``clips`` are left out: the opening and ending lengths are given apart.
    Without the film's ``layout`` (music made after the render), joins are scaled from the
    shots' lengths and there are no chapter times to follow.
    """
    clips = [clip for clip in clips if not clip.is_title_screen]
    elapsed = list(accumulate((clip.duration for clip in clips), initial=0.0))
    total = elapsed[-1]
    if layout:
        title_seconds, ending_seconds = layout.opening, layout.ending
    content = (film_seconds or 0.0) - title_seconds - ending_seconds
    if not film_seconds or total <= 0 or content <= 0:
        return None

    def join(index: int) -> float:
        if layout:
            return layout.joins[clips[index].asset_id]
        # Joins overlap, so the clips add up to more than the film between its cards.
        return title_seconds + elapsed[index] * (content / total)

    plan = read_plan(attempt) or {}
    with_music = _with_music(plan)
    limit = min(_MAX_QUIET_SECONDS, film_seconds * _MAX_QUIET_SHARE)
    chapters = tuple(sorted(layout.cards.values())) if layout else ()
    videos = _video_stretches(clips, with_music, join, limit)
    start = _moment_start(clips, plan)
    moment = None
    quiet = 0.0
    if start is not None:
        moment = join(start)
        quiet = min(moment - join(_calm_before(clips[:start], with_music)), limit)
        logger.info("The film's biggest moment starts at %.0f s of %.0f s", moment, film_seconds)
    elif chapters or videos:
        logger.info(
            "The film has no clear biggest moment. Its song follows %d chapters and %d long videos",
            len(chapters),
            len(videos),
        )
    else:
        logger.info("The film has no clear biggest moment; its song plays through")
        return None
    return FilmShape(
        film_seconds,
        moment,
        quiet if quiet >= _MIN_QUIET_SECONDS else 0.0,
        title_seconds,
        ending_seconds,
        chapters,
        videos,
    )
