"""Where a film's biggest moment starts, and how long the calm before it lasts.

The saved plan says which story each picture carries and when it was taken. The biggest moment is
the story with the most screen time or, where one story is most of the film (a trip), the day with
the most. It has to lead the next one clearly; a film without such a lead has no biggest moment,
and its song plays through as Flash wrote it. The calm before it is the run of stills with no
music of their own and no crowd that ends where it starts.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from immich_memories.audio.film_mood import GROUP_FACES, read_plan
from immich_memories.audio.score_shape import FilmShape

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


def _calm_before(clips: Sequence[Any], with_music: set[str]) -> float:
    """The seconds of the calm shots that run up to the end of ``clips``."""
    seconds = 0.0
    for clip in reversed(clips):
        loud = clip.has_music or clip.asset_id in with_music
        if not clip.is_photo or loud or len(clip.known_faces.faces) >= GROUP_FACES:
            break
        seconds += clip.duration
    return seconds


def _moment_start(clips: Sequence[Any], plan: Mapping[str, Any]) -> int | None:
    """The index of the shot that opens the biggest moment, or None for a film without one."""
    total = sum(clip.duration for clip in clips)
    for group_of in _carried(plan):
        starts: dict[str, int] = {}
        screen: dict[str, float] = defaultdict(float)
        for index, clip in enumerate(clips):
            if group := group_of.get(clip.asset_id):
                starts.setdefault(group, index)
                screen[group] += clip.duration
        ranked = sorted(screen, key=lambda group: screen[group], reverse=True)
        if not ranked or screen[ranked[0]] > total * _MOMENT_SHARE:
            continue  # one story is most of the film: its days tell the moments apart
        runner_up = screen[ranked[1]] if len(ranked) > 1 else 0.0
        return starts[ranked[0]] if screen[ranked[0]] >= runner_up * _CLEAR_LEAD else None
    return None


def read_film_shape(
    clips: Sequence[Any],
    attempt: Path | None,
    film_seconds: float | None,
    *,
    title_seconds: float = 0.0,
    ending_seconds: float = 0.0,
) -> FilmShape | None:
    """What the film asks of its song, or None when it should simply play through.

    Title cards among ``clips`` are left out: the opening and ending lengths are given apart.
    """
    clips = [clip for clip in clips if not clip.is_title_screen]
    total = sum(clip.duration for clip in clips)
    content = (film_seconds or 0.0) - title_seconds - ending_seconds
    if not film_seconds or total <= 0 or content <= 0:
        return None
    plan = read_plan(attempt) or {}
    start = _moment_start(clips, plan)
    if start is None:
        return None
    # Joins overlap, so the clips add up to more than the film between its cards.
    scale = content / total
    before = clips[:start]
    calm = _calm_before(before, _with_music(plan)) * scale
    quiet = min(calm, _MAX_QUIET_SECONDS, film_seconds * _MAX_QUIET_SHARE)
    return FilmShape(
        film_seconds,
        title_seconds + sum(clip.duration for clip in before) * scale,
        quiet if quiet >= _MIN_QUIET_SECONDS else 0.0,
        title_seconds,
        ending_seconds,
    )
