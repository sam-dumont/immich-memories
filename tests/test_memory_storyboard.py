"""The storyboard is the cut in shot order, read from the plan and the projection alone."""

from __future__ import annotations

import json
from pathlib import Path

from immich_memories.operations.storyboard import read_storyboard, storyboard_from_plan
from immich_memories.processing import slot_timing


def _plan() -> dict:
    return {
        "story": {
            "thesis": "One synthetic month, three days of test patterns.",
            "episodes": [
                {"episode": "S0002", "title": "The closing captures", "weight": "glimpse"},
                {"key": "S0001", "title": "The first captures", "weight": "dominant"},
            ],
        },
        "carriers": [
            {
                "asset_id": "photo-late",
                "kind": "still",
                "seconds": 4.0,
                "taken": "2024-07-22T14:10:00+00:00",
                "story_episode": "S0002",
                "depicted_moment": "M9",
            },
            {
                "asset_id": "video-second",
                "kind": "video",
                "seconds": 4.0,
                "taken": "2024-06-09T10:15:00+00:00",
                "story_episode": "S0001",
                "depicted_moment": "M2",
            },
            {
                "asset_id": "photo-first",
                "kind": "still",
                "seconds": 4.0,
                "taken": "2024-06-08T10:15:00+00:00",
                "story_episode": "S0001",
                "depicted_moment": "M1",
            },
        ],
        "content_seconds": 12.0,
    }


def _projection() -> dict:
    return {
        "format": "editorial-source-rendering-v1",
        "intervals": {"video-second": [3.0, 8.5], "photo-first": [0.0, 4.0], "photo-late": [0, 4]},
    }


def test_shots_come_in_capture_order_and_keep_their_story_and_moment() -> None:
    board = storyboard_from_plan(_plan(), _projection())

    assert [shot.asset_id for shot in board.shots] == ["photo-first", "video-second", "photo-late"]
    assert [shot.story_title for shot in board.shots] == [
        "The first captures",
        "The first captures",
        "The closing captures",
    ]
    assert [shot.moment for shot in board.shots] == ["M1", "M2", "M9"]


def test_running_timecodes_add_up_to_the_planned_content() -> None:
    board = storyboard_from_plan(_plan(), _projection())

    # The projection's interval is what the renderer holds, so it wins over the carrier's seconds.
    assert [shot.seconds for shot in board.shots] == [4.0, 5.5, 4.0]
    assert [shot.start for shot in board.shots] == [0.0, 4.0, 9.5]
    assert board.total_seconds == 13.5
    assert board.shots[-1].timecode == "0:09"


def test_without_a_projection_the_carrier_seconds_are_the_shot_length() -> None:
    board = storyboard_from_plan(_plan(), None)

    assert board.total_seconds == 12.0 == _plan()["content_seconds"]


def test_a_day_change_inside_a_story_and_a_month_change_are_both_marked() -> None:
    board = storyboard_from_plan(_plan(), _projection())

    first, second, third = board.shots
    assert (first.day, first.new_day) == ("2024-06-08", True)
    assert (second.day, second.new_day) == ("2024-06-09", True)
    # Same story, new day: the loose grouping shows as a day that changed under one title.
    assert second.story_title == first.story_title
    assert [shot.chapter for shot in board.shots] == ["June 2024", "", "July 2024"]


def test_an_attempt_directory_is_read_only_when_it_holds_a_plan(tmp_path: Path) -> None:
    assert read_storyboard(tmp_path) is None

    (tmp_path / "plan.private.json").write_text(json.dumps(_plan()))
    board = read_storyboard(tmp_path)
    assert board is not None and len(board.shots) == 3

    (tmp_path / "render-projection.private.json").write_text(json.dumps(_projection()))
    board = read_storyboard(tmp_path)
    assert board is not None and board.total_seconds == 13.5


def _timed_plan() -> dict:
    """A plan the way a certified run writes it: with the timeline it will be rendered to."""
    return _plan() | {
        "render_timing": {
            "policy": {"transition": "smart", "transition_duration": 0.5},
            "timeline": {
                "target_duration": 30.0,
                "content_budget": 6.75,
                "title_budget": 10.5,
                "title_duration": 3.5,
                "ending_duration": 7.0,
                "divider_duration": 2.0,
                "max_dividers": 0,
            },
            "source_ids": ["photo-first", "video-second", "photo-late"],
            "sha256": "the reader never re-binds, so it never checks this",
        },
        "duration_realization": {
            "content_budget_seconds": 6.75,
            "selected_content_seconds": 13.5,
        },
    }


def test_shots_are_timed_and_placed_the_way_the_renderer_will_play_them() -> None:
    """The renderer trims the content to its budget and the opening card plays first.

    The title and ending play half a second and a second of their clip, as far as
    it can spare them, so the first and last shots hold that much less on screen.
    """
    board = storyboard_from_plan(_timed_plan(), _projection())

    assert [shot.seconds for shot in board.shots] == [1.5, 2.75, 1.0]
    # Each shot is a day of its own, so smart fades between them; a 1.5 s shot has no
    # room for the long fade a new day gets, so they play the plain 0.5 s one.
    assert [shot.start for shot in board.shots] == [3.5, 4.5, 6.75]
    assert board.shots[-1].timecode == "0:06"
    assert board.summary_label == "3 pictures, 0:05 of pictures and video, about 0:14 of film"


def test_crossfades_and_month_cards_both_move_the_shot_timecodes() -> None:
    plan = _timed_plan()
    timing = plan["render_timing"]
    timing["policy"].update(transition="crossfade", transition_duration=1.0)
    timing["timeline"].update(max_dividers=1, title_budget=12.5)

    board = storyboard_from_plan(plan, _projection())

    # Content-backed intro/ending cut. A 1 s fade needs 1 s from each side, so only the
    # join between the 2.75 s shot and the divider fades; the renderer cuts the others.
    assert [shot.start for shot in board.shots] == [3.5, 5.0, 8.75]
    assert board.film_seconds == 16.75
    assert board.shots[-1].start + board.shots[-1].seconds + 7 == board.film_seconds


def test_no_titles_three_four_second_shots_with_one_second_fades_run_ten_seconds() -> None:
    plan = _timed_plan()
    plan.pop("duration_realization")
    plan["render_timing"]["policy"].update(transition="crossfade", transition_duration=1.0)
    plan["render_timing"]["timeline"].update(
        content_budget=12, title_budget=0, title_duration=0, ending_duration=0
    )

    board = storyboard_from_plan(plan, None)

    assert [shot.start for shot in board.shots] == [0, 3, 6]
    assert board.film_seconds == 10


def _two_shared_screens() -> dict:
    """Eight photos of 4 s, two pairs of them on one screen: 24 s on screen, all of the budget."""
    plan = _timed_plan()
    slots = {"b": ["b", "c"], "c": ["b", "c"], "f": ["f", "g"], "g": ["f", "g"]}
    plan["carriers"] = [
        {
            "asset_id": name,
            "kind": "still",
            "seconds": 4.0,
            "taken": f"2024-06-08T{10 + hour}:15:00+00:00",
            "slot": slots.get(name, [name]),
        }
        for hour, name in enumerate("abcdefgh")
    ]
    plan["render_timing"]["policy"].update(transition="none", transition_duration=0.0)
    plan["render_timing"]["timeline"].update(
        content_budget=24.0, title_budget=0.0, title_duration=0.0, ending_duration=0.0
    )
    plan["duration_realization"] = {"content_budget_seconds": 24.0}
    return plan


def test_a_shared_screen_counts_once_against_the_budget(monkeypatch) -> None:
    """Counting its second picture too shrank every shot, and the drift grew along the film."""
    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", "none")

    board = storyboard_from_plan(_two_shared_screens(), None)

    shots = {shot.asset_id: shot for shot in board.shots}
    # A pair of 4 s photos holds 5 s: the longest one's time and a quarter of the other's.
    assert [shots[name].start for name in "abcdefgh"] == [0, 4, 4, 9, 13, 17, 17, 22]
    assert shots["a"].seconds == 4.0 and shots["b"].seconds == shots["c"].seconds == 5.0
    assert board.film_seconds == 26.0
    # Two pictures on one screen are one stretch of film.
    assert board.total_seconds == 26.0


def test_a_shared_screen_counts_once_in_a_plan_without_a_timeline() -> None:
    plan = _two_shared_screens()
    plan.pop("render_timing")

    assert {shot.seconds for shot in storyboard_from_plan(plan, None).shots} == {4.0}


def test_a_rendered_film_is_timed_from_what_it_played() -> None:
    preview = storyboard_from_plan(_timed_plan(), _projection())

    board = preview.as_rendered({"photo-first": (3.5, 2.1), "photo-late": (5.6, 3.0)}, 15.9)

    first, second, last = board.shots
    assert (first.start, first.seconds) == (3.5, 2.1)
    assert (last.start, last.seconds) == (5.6, 3.0)
    # A source that couldn't be prepared left the film: it takes none of its time.
    assert (second.start, second.seconds) == (5.6, 0.0)
    assert second.note == "not in the film: it could not be rendered"
    assert board.summary_label == "3 pictures, 0:05 of pictures and video, 0:15 of film"


def _trip_plan() -> dict:
    """A trip cut with two places a few hundred kilometres apart, laid out like a certified run."""
    plan = _timed_plan()
    plan["carriers"] = [
        {
            "asset_id": "north",
            "kind": "still",
            "seconds": 4.0,
            "taken": "2024-06-08T10:00:00+00:00",
        },
        {
            "asset_id": "south",
            "kind": "still",
            "seconds": 4.0,
            "taken": "2024-06-09T10:00:00+00:00",
        },
    ]
    plan["locations"] = {
        "north": {"latitude": 48.86, "longitude": 2.35, "location_name": "A"},
        "south": {"latitude": 45.76, "longitude": 4.84, "location_name": "B"},
    }
    plan["render_timing"]["policy"].update(
        memory_type="trip",
        transition="none",
        transition_duration=0.0,
        title_settings_json=json.dumps({"show_location_cards": True}),
    )
    plan["render_timing"]["timeline"].update(content_budget=8.0, title_budget=30.0, max_dividers=3)
    return plan


def test_a_trip_with_maps_counts_its_flights_in_the_film_it_promises() -> None:
    """The intro and the card between places are map flights of 6 to 8 s, not 3 s cards.

    The plan records no map setting, so the estimate learns it from the caller: the same
    `network.map_tiles` and home base the render is given.
    """
    plain = storyboard_from_plan(_trip_plan(), None)
    with_maps = storyboard_from_plan(
        _trip_plan(),
        None,
        title_extras={
            "map_tiles": True,
            "trip_title_text": "A WEEK SOUTH",
            "home_lat": 50.85,
            "home_lon": 4.35,
        },
    )

    # Two flights (home to the first place, then one place to the next) of at least 6 s each,
    # in place of a plain title card and a plain location card.
    assert with_maps.film_seconds - plain.film_seconds >= 6.0
    assert with_maps.film_seconds > 8 + 12
