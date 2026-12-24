"""Where a film's biggest moment starts, and how long the calm before it lasts.

The saved plan weighs each story and says which pictures carry it. A film has a biggest moment
when one of its dominant stories holds more screen time than any other, and it is a moment rather
than the whole film: at most half of it. The calm before it is the run of stills with no music of
their own and no crowd that ends where it starts. Any other film's song plays through as Flash
wrote it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories.audio.film_mood import GROUP_FACES, read_plan
from immich_memories.audio.score_shape import FilmShape

if TYPE_CHECKING:
    from immich_memories.processing.timeline_preview import PlannedLayout

_MOMENT_SHARE = 0.5
# A shorter quiet part is a hiccup in the song; a longer one, or more than this share of the
# film, takes it over.
_MIN_QUIET_SECONDS = 6.0
_MAX_QUIET_SECONDS = 20.0
_MAX_QUIET_SHARE = 0.2


def _dominant_pictures(plan: Mapping[str, Any]) -> dict[str, str]:
    """Picture -> the dominant story it carries."""
    dominant = {
        story.get("episode")
        for story in (plan.get("story") or {}).get("episodes") or ()
        if isinstance(story, Mapping) and story.get("weight") == "dominant"
    }
    return {
        str(row.get("asset_id")): str(row["story_episode"])
        for row in plan.get("carriers") or ()
        if isinstance(row, Mapping) and row.get("story_episode") in dominant
    }


def _with_music(plan: Mapping[str, Any]) -> set[str]:
    """The pictures whose own sound is music; the clips of a film not yet drawn don't say."""
    return {
        str(row.get("asset_id"))
        for row in plan.get("carriers") or ()
        if isinstance(row, Mapping) and row.get("has_music")
    }


def _calm_before(clips: Sequence[Any], with_music: set[str]) -> int:
    """Where the run of calm shots that ends ``clips`` starts."""
    start = len(clips)
    for clip in reversed(clips):
        loud = clip.has_music or clip.asset_id in with_music
        if not clip.is_photo or loud or len(clip.known_faces.faces) >= GROUP_FACES:
            break
        start -= 1
    return start


def _moment_start(clips: Sequence[Any], plan: Mapping[str, Any]) -> int | None:
    """The index of the shot that opens the biggest moment, or None for a film without one."""
    total = sum(clip.duration for clip in clips)
    carries = _dominant_pictures(plan)
    starts: dict[str, int] = {}
    screen: dict[str, float] = defaultdict(float)
    for index, clip in enumerate(clips):
        if story := carries.get(clip.asset_id):
            starts.setdefault(story, index)
            screen[story] += clip.duration
    ranked = sorted(screen, key=lambda story: screen[story], reverse=True)
    if not ranked or (len(ranked) > 1 and screen[ranked[0]] == screen[ranked[1]]):
        return None
    if screen[ranked[0]] > total * _MOMENT_SHARE:
        return None
    return starts[ranked[0]]


def biggest_moment(clips: Sequence[Any], attempt: Path | None) -> str | None:
    """The asset id of the shot that opens the film's biggest moment, or None."""
    clips = [clip for clip in clips if not clip.is_title_screen]
    start = _moment_start(clips, read_plan(attempt) or {})
    return None if start is None else clips[start].asset_id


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
    With the film's ``layout``, the moment, the calm before it and the cards at both ends are
    the laid-out ones; without one (music made after the render) they are scaled from the
    shots' lengths.
    """
    clips = [clip for clip in clips if not clip.is_title_screen]
    total = sum(clip.duration for clip in clips)
    if layout:
        title_seconds, ending_seconds = layout.opening, layout.ending
    content = (film_seconds or 0.0) - title_seconds - ending_seconds
    if not film_seconds or total <= 0 or content <= 0:
        return None
    plan = read_plan(attempt) or {}
    start = _moment_start(clips, plan)
    if start is None:
        return None
    calm_start = _calm_before(clips[:start], _with_music(plan))
    if layout:
        moment = layout.joins[clips[start].asset_id]
        calm = moment - layout.joins[clips[calm_start].asset_id]
    else:
        # Joins overlap, so the clips add up to more than the film between its cards.
        scale = content / total
        moment = title_seconds + sum(clip.duration for clip in clips[:start]) * scale
        calm = sum(clip.duration for clip in clips[calm_start:start]) * scale
    quiet = min(calm, _MAX_QUIET_SECONDS, film_seconds * _MAX_QUIET_SHARE)
    return FilmShape(
        film_seconds,
        moment,
        quiet if quiet >= _MIN_QUIET_SECONDS else 0.0,
        title_seconds,
        ending_seconds,
    )
