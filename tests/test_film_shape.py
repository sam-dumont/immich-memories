"""Whether a film calls for a quiet part, from its saved plan and its clips."""

from __future__ import annotations

import json

from immich_memories.audio.film_shape import biggest_moment, read_film_shape
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.timeline_preview import PlannedLayout


def _film(
    tmp_path,
    weights: dict[str, str],
    stories: list[str],
    seconds: float = 100.0,
    *,
    stills: str = "",
    music: str = "",
    **cards,
):
    """A plan of 4 s shots, one story each letter in ``stories``; ``stills`` marks the
    photographs with a "p" and ``music`` the shots with music of their own.
    """
    carriers = [
        {"asset_id": f"a{i}", "story_episode": s, "has_music": music[i : i + 1] == "m"}
        for i, s in enumerate(stories)
    ]
    episodes = [{"episode": key, "weight": weight} for key, weight in weights.items()]
    plan = {"story": {"episodes": episodes}, "carriers": carriers}
    (tmp_path / "plan.private.json").write_text(json.dumps(plan))
    clips = [
        AssemblyClip(
            path=tmp_path / "x",
            duration=4.0,
            asset_id=f"a{i}",
            is_photo=stills[i : i + 1] == "p",
        )
        for i in range(len(stories))
    ]
    return read_film_shape(clips, tmp_path, seconds, **cards)


def test_the_one_dominant_story_is_the_biggest_moment(tmp_path):
    shape = _film(tmp_path, {"a": "minor", "b": "dominant"}, list("aaaaaabbaa"))

    assert shape is not None
    assert (shape.film_seconds, shape.moment_seconds) == (100.0, 60.0)


def test_a_film_with_no_dominant_story_plays_through(tmp_path):
    assert _film(tmp_path, {"a": "major", "b": "minor"}, list("aaaaaabbaa")) is None


def test_a_film_with_two_equal_moments_plays_through(tmp_path):
    assert _film(tmp_path, {"a": "dominant", "b": "dominant"}, list("aaaaabbbbb")) is None


def test_a_story_that_is_most_of_the_film_is_not_a_moment_in_it(tmp_path):
    assert _film(tmp_path, {"a": "minor", "b": "dominant"}, list("aaabbbbbbb")) is None


def test_a_film_without_a_saved_plan_or_a_length_plays_through(tmp_path):
    assert read_film_shape([], None, 100.0) is None
    assert _film(tmp_path, {"b": "dominant"}, list("aab"), seconds=0) is None


_PLAN = {"a": "minor", "b": "dominant"}
_STORIES = list("aaaaaaaabbaaaaaaaaaa")


def test_the_calm_before_the_moment_is_its_run_of_quiet_stills(tmp_path):
    shape = _film(tmp_path, _PLAN, _STORIES, 80.0, stills="ppp.pppp")

    assert (shape.moment_seconds, shape.quiet_seconds) == (32.0, 16.0)


def test_a_shot_with_music_of_its_own_ends_the_calm(tmp_path):
    shape = _film(tmp_path, _PLAN, _STORIES, 80.0, stills="pppppppp", music=".....m")

    assert shape.quiet_seconds == 8.0


def test_a_calm_too_short_to_hear_is_no_quiet_part(tmp_path):
    shape = _film(tmp_path, _PLAN, _STORIES, 80.0, stills=".......p")

    assert shape is not None and shape.quiet_seconds == 0


def test_a_long_calm_does_not_take_over_the_film(tmp_path):
    shape = _film(tmp_path, _PLAN, _STORIES, 80.0, stills="pppppppp")

    assert shape.quiet_seconds == 16.0


def test_the_cards_size_the_intro_and_outro_and_move_the_moment(tmp_path):
    shape = _film(tmp_path, _PLAN, _STORIES, 86.0, title_seconds=3.5, ending_seconds=2.5)

    assert (shape.intro_seconds, shape.outro_seconds) == (3.5, 2.5)
    assert shape.moment_seconds == 3.5 + 32.0


def test_the_films_cards_are_not_counted_among_its_shots(tmp_path):
    carriers = [{"asset_id": f"a{i}", "story_episode": s} for i, s in enumerate("aaab")]
    weights = [{"episode": "a", "weight": "minor"}, {"episode": "b", "weight": "dominant"}]
    plan = {"story": {"episodes": weights}, "carriers": carriers}
    (tmp_path / "plan.private.json").write_text(json.dumps(plan))
    shots = [AssemblyClip(tmp_path / "x", 4.0, asset_id=f"a{i}") for i in range(4)]
    card = AssemblyClip(tmp_path / "x", 3.5, asset_id="title", is_title_screen=True)

    shape = read_film_shape([card, *shots], tmp_path, 19.5, title_seconds=3.5)

    assert shape is not None and shape.moment_seconds == 3.5 + 12.0


def test_the_moment_is_named_by_the_shot_that_opens_it(tmp_path):
    _film(tmp_path, {"a": "minor", "b": "dominant"}, list("aaaaaabbaa"))
    clips = [AssemblyClip(tmp_path / "x", 4.0, asset_id=f"a{i}") for i in range(10)]

    assert biggest_moment(clips, tmp_path) == "a6"
    assert biggest_moment(clips, None) is None


def test_a_laid_out_film_gives_the_moment_its_own_second(tmp_path):
    # Cards and a map put the shots later than their lengths add up to.
    layout = PlannedLayout(
        joins={f"a{i}": 8.0 + 3.5 * i for i in range(20)}, opening=8.0, ending=4.5, seconds=82.0
    )

    shape = _film(tmp_path, _PLAN, _STORIES, 82.0, stills="ppp.pppp", layout=layout)

    assert shape is not None
    assert shape.moment_seconds == layout.joins["a8"]
    assert shape.quiet_seconds == layout.joins["a8"] - layout.joins["a4"]
    assert (shape.intro_seconds, shape.outro_seconds) == (8.0, 4.5)
