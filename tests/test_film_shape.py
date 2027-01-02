"""Whether a film calls for a quiet part, from its saved plan and its clips."""

from __future__ import annotations

import json

from immich_memories.audio.film_shape import biggest_moment, read_film_shape
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.timeline_preview import PlannedLayout


def _film(
    tmp_path,
    stories: str,
    seconds: float = 100.0,
    *,
    days: str = "",
    stills: str = "",
    music: str = "",
    **cards,
):
    """A plan of 4 s shots as the rules reader leaves it: one story each letter in ``stories``,
    none weighed above "major". ``days`` gives each shot's day of the month (one digit),
    ``stills`` marks the photographs with a "p" and ``music`` the shots with music of their own.
    """
    carriers = [
        {
            "asset_id": f"a{i}",
            "story_episode": s,
            "taken": f"2031-06-0{days[i : i + 1] or 1}T12:00:00+02:00",
            "has_music": music[i : i + 1] == "m",
        }
        for i, s in enumerate(stories)
    ]
    episodes = [{"episode": key, "weight": "major"} for key in sorted(set(stories))]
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


def test_the_story_with_the_most_screen_time_is_the_biggest_moment(tmp_path):
    shape = _film(tmp_path, "aaabbbbccc")

    assert shape is not None
    assert (shape.film_seconds, shape.moment_seconds) == (100.0, 30.0)


def test_a_film_whose_largest_story_barely_leads_plays_through(tmp_path):
    assert _film(tmp_path, "aaaaabbbbbbcccc") is None  # 6 shots against 5


def test_a_film_with_two_equal_stories_plays_through(tmp_path):
    assert _film(tmp_path, "aaaabbbbcc") is None


def test_a_trip_told_as_one_story_peaks_on_its_fullest_day(tmp_path):
    shape = _film(tmp_path, "aaaaaaaaaa", days="1112222334")

    assert shape is not None and shape.moment_seconds == 30.0


def test_a_story_that_is_most_of_the_film_peaks_on_the_films_fullest_day(tmp_path):
    shape = _film(tmp_path, "abbbbbbbbc", days="1223333445")

    assert shape is not None and shape.moment_seconds == 30.0


def test_a_trip_with_no_fuller_day_plays_through(tmp_path):
    assert _film(tmp_path, "aaaaaaaaa", days="111222333") is None


def test_a_film_that_is_one_story_of_one_day_plays_through(tmp_path):
    assert _film(tmp_path, "aaaaaaaaaa") is None


def test_a_day_that_is_most_of_the_film_is_not_a_moment_in_it(tmp_path):
    assert _film(tmp_path, "aaaaaaaaaa", days="1122222223") is None


def test_shots_without_a_day_are_no_day_of_their_own(tmp_path):
    carriers = [{"asset_id": f"a{i}", "story_episode": "a"} for i in range(10)]
    (tmp_path / "plan.private.json").write_text(json.dumps({"carriers": carriers}))
    clips = [AssemblyClip(tmp_path / "x", 4.0, asset_id=f"a{i}") for i in range(10)]

    assert biggest_moment(clips, tmp_path) is None


def test_a_film_without_a_saved_plan_or_a_length_plays_through(tmp_path):
    assert read_film_shape([], None, 100.0) is None
    assert _film(tmp_path, "aaabbbbccc", seconds=0) is None


# The largest story opens on the ninth shot, 32 s in.
_STORIES = "aaaaccccbbbbbbbbdddd"


def test_the_calm_before_the_moment_is_its_run_of_quiet_stills(tmp_path):
    shape = _film(tmp_path, _STORIES, 80.0, stills="ppp.pppp")

    assert (shape.moment_seconds, shape.quiet_seconds) == (32.0, 16.0)


def test_a_shot_with_music_of_its_own_ends_the_calm(tmp_path):
    shape = _film(tmp_path, _STORIES, 80.0, stills="pppppppp", music=".....m")

    assert shape.quiet_seconds == 8.0


def test_a_calm_too_short_to_hear_is_no_quiet_part(tmp_path):
    shape = _film(tmp_path, _STORIES, 80.0, stills=".......p")

    assert shape is not None and shape.quiet_seconds == 0


def test_a_long_calm_does_not_take_over_the_film(tmp_path):
    shape = _film(tmp_path, _STORIES, 80.0, stills="pppppppp")

    assert shape.quiet_seconds == 16.0


def test_the_cards_size_the_intro_and_outro_and_move_the_moment(tmp_path):
    shape = _film(tmp_path, _STORIES, 86.0, title_seconds=3.5, ending_seconds=2.5)

    assert (shape.intro_seconds, shape.outro_seconds) == (3.5, 2.5)
    assert shape.moment_seconds == 3.5 + 32.0


def test_the_films_cards_are_not_counted_among_its_shots(tmp_path):
    _film(tmp_path, "aaabbbbccc")
    shots = [AssemblyClip(tmp_path / "x", 4.0, asset_id=f"a{i}") for i in range(10)]
    card = AssemblyClip(tmp_path / "x", 3.5, asset_id="title", is_title_screen=True)

    shape = read_film_shape([card, *shots], tmp_path, 43.5, title_seconds=3.5)

    assert shape is not None and shape.moment_seconds == 3.5 + 12.0


def test_the_moment_is_named_by_the_shot_that_opens_it(tmp_path):
    _film(tmp_path, "aaabbbbccc")
    clips = [AssemblyClip(tmp_path / "x", 4.0, asset_id=f"a{i}") for i in range(10)]

    assert biggest_moment(clips, tmp_path) == "a3"
    assert biggest_moment(clips, None) is None


def test_a_laid_out_film_gives_the_moment_its_own_second(tmp_path):
    # Cards and a map put the shots later than their lengths add up to.
    layout = PlannedLayout(
        joins={f"a{i}": 8.0 + 3.5 * i for i in range(20)}, opening=8.0, ending=4.5, seconds=82.0
    )

    shape = _film(tmp_path, _STORIES, 82.0, stills="ppp.pppp", layout=layout)

    assert shape is not None
    assert shape.moment_seconds == layout.joins["a8"]
    assert shape.quiet_seconds == layout.joins["a8"] - layout.joins["a4"]
    assert (shape.intro_seconds, shape.outro_seconds) == (8.0, 4.5)


def test_a_group_that_stands_for_several_stories_gives_each_its_share(tmp_path):
    """The group holds the last shot of "a" and half of "b"."""
    _film(tmp_path, "aaabbbbbbccc")
    shots = [
        AssemblyClip(path=tmp_path / "x", duration=4.0, asset_id=f"a{i}", is_photo=True)
        for i in range(12)
    ]
    group = AssemblyClip(
        path=tmp_path / "x",
        duration=16.0,
        asset_id="a2",
        is_photo=True,
        instead=tuple(shots[2:6]),
    )

    # Counted whole for "a", it would put the biggest moment on the first shot.
    assert biggest_moment([*shots[:2], group, *shots[6:]], tmp_path) == "a2"


def test_a_moment_that_opens_on_music_of_its_own_leaves_the_peak_to_the_next(tmp_path):
    assert _film(tmp_path, "aabbbbbccc").moment_seconds == 20.0
    shape = _film(tmp_path, "aabbbbbccc", music="--m-------")

    assert shape is not None and shape.moment_seconds == 70.0


def test_a_film_whose_moments_all_open_on_music_of_their_own_plays_through(tmp_path):
    assert _film(tmp_path, "aabbbbbccc", music="m-m----m--") is None


def test_music_later_in_the_moment_leaves_the_peak_where_it_is(tmp_path):
    assert _film(tmp_path, "aabbbbbccc", music="-----m----").moment_seconds == 20.0


def _two_cards():
    return PlannedLayout(
        joins={f"a{i}": t for i, t in enumerate((0, 4, 8, 14, 18, 22, 26, 32, 36, 40))},
        opening=0,
        ending=0,
        seconds=44,
        cards={"a7": 30.0, "a3": 12.0},
    )


def test_the_song_gets_the_chapter_cards_in_order(tmp_path):
    shape = _film(tmp_path, "aaabbbbccc", 44.0, layout=_two_cards())

    assert shape.chapter_seconds == (12.0, 30.0)
    assert shape.moment_seconds == 14.0


def test_chapters_still_count_without_a_biggest_moment(tmp_path):
    shape = _film(tmp_path, "aaaabbbbcc", 44.0, layout=_two_cards())

    assert shape is not None
    assert shape.moment_seconds is None and shape.quiet_seconds == 0
    assert shape.chapter_seconds == (12.0, 30.0)


def _photos_and_video(tmp_path):
    clips = [AssemblyClip(tmp_path / "x", 4.0, asset_id=f"a{i}", is_photo=True) for i in range(16)]
    clips[5] = AssemblyClip(tmp_path / "x", 12.0, asset_id="a5")
    return clips


def test_a_long_video_gets_a_quiet_stretch_at_its_join(tmp_path):
    clips = _photos_and_video(tmp_path)
    joins = {f"a{i}": 3.5 * i + (8 if i > 5 else 0) for i in range(16)}
    layout = PlannedLayout(joins, 0.0, 0.0, 64.5)

    shape = read_film_shape(clips, None, layout.seconds, layout=layout)

    assert shape is not None and shape.moment_seconds is None
    assert shape.video_stretches == ((17.5, 29.5),)


def test_without_a_layout_only_the_video_join_scales_to_the_film(tmp_path):
    # 72 s of shots fit in 54 s between the title and ending.
    shape = read_film_shape(
        _photos_and_video(tmp_path), None, 60.0, title_seconds=2.0, ending_seconds=4.0
    )

    assert shape is not None
    assert shape.video_stretches == ((17.0, 29.0),)


def test_a_long_video_with_its_own_music_gets_no_quiet_stretch(tmp_path):
    clips = _photos_and_video(tmp_path)
    clips[5].has_music = True
    assert read_film_shape(clips, None, 72.0) is None

    # Before assembly the saved plan is the only one that knows about the music.
    clips[5].has_music = False
    _film(tmp_path, "a" * 16, music=".....m")
    assert read_film_shape(clips, tmp_path, 72.0) is None
