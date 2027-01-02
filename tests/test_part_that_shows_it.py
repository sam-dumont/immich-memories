"""A video plays the part in which something happens or somebody shows, not the empty rest."""

from __future__ import annotations

import pytest

from immich_memories.analysis.clips.happening import Moment, part_to_play, shows_more

RAW = 20.0


def _shown(*, moves=(), faces=(), always=0.0, raw=RAW):
    """Half seconds of a video: ``moves`` and ``faces`` are (start, end, how much)."""

    def at(spans, t):
        return max((much for start, end, much in spans if start <= t < end), default=0.0)

    return [
        Moment(n / 2, at(moves, n / 2) or always, at(faces, n / 2)) for n in range(int(raw * 2))
    ]


def _plays(shown, *, today=0.0, hold=4.0, longest=None, speech=(), obstructed=()):
    start, seconds = part_to_play(
        shown,
        otherwise=today,
        hold=hold,
        longest=longest or hold,
        duration=RAW,
        speech=speech,
        obstructed=obstructed,
    )
    return start, start + seconds


@pytest.mark.parametrize(
    ("moves", "faces"),
    [
        pytest.param([(12, 15, 9.0)], [], id="riders-pass"),
        pytest.param([(12, 15, 4.0)], [], id="a-dog-runs-through"),
        pytest.param([], [(12, 15, 0.08)], id="a-small-child-looks-up"),
    ],
)
def test_the_empty_rest_makes_room_for_what_happens(moves, faces):
    start, end = _plays(_shown(moves=moves, faces=faces))
    assert start <= 12
    assert end >= 15


@pytest.mark.parametrize("always", [0.0, 0.4, 6.0])
def test_a_video_that_is_the_same_all_along_keeps_the_part_it_plays_today(always):
    assert _plays(_shown(always=always), today=7.0) == (7.0, 11.0)


def test_a_part_hardly_better_is_not_taken():
    shown = _shown(moves=[(3, 7, 5.0), (12, 16, 5.8)])
    assert _plays(shown, today=3.0) == (3.0, 7.0)


@pytest.mark.parametrize("today", [13.0, 9.0], ids=["starts-in-it", "ends-in-it"])
def test_the_biggest_movement_is_never_cut_in_the_middle(today):
    start, end = _plays(_shown(moves=[(12, 14.5, 9.0)], always=2.0), today=today)
    assert start <= 12
    assert end >= 14.5


def test_of_two_equal_parts_the_one_without_a_finger_on_the_lens_plays():
    shown = _shown(moves=[(3, 7, 5.0), (12, 16, 5.0)])
    assert _plays(shown, today=3.0, obstructed=(4.0, 5.0)) == (12.0, 16.0)


def test_somebody_in_view_beats_a_car_that_passes():
    start, end = _plays(_shown(moves=[(2, 4, 8.0)], faces=[(10, 14, 0.2)], always=1.0), today=1.0)
    assert (start, end) == (10.0, 14.0)


def test_a_part_does_not_open_in_the_middle_of_what_somebody_in_view_says():
    shown = _shown(moves=[(11, 14, 6.0)], faces=[(9, 15, 0.2)])
    start, _end = _plays(shown, speech=[(10.2, 14.8)])
    assert not 10.2 < start < 14.8


def test_a_speaker_system_with_nobody_in_view_holds_nothing_back():
    start, end = _plays(_shown(moves=[(11, 14, 6.0)]), speech=[(0.0, 20.0)])
    assert start <= 11
    assert end >= 14


def test_more_time_is_only_taken_while_something_shows():
    short = _plays(_shown(moves=[(12, 15, 9.0)]), longest=12.0)
    long = _plays(_shown(faces=[(6, 17, 0.2)]), longest=12.0)
    assert short[1] - short[0] <= 5
    assert long[1] - long[0] >= 10.5


def test_a_view_that_never_changes_may_take_all_its_time():
    start, end = _plays(_shown(always=2.0), longest=12.0)
    assert end - start == 12.0


def test_a_video_nobody_could_measure_plays_as_it_does_today():
    assert part_to_play([], otherwise=3.0, hold=4.0, longest=9.0, duration=RAW, speech=()) is None


def _riding(people):
    """A camera that rides along: the roadside always moves; so many are ahead each half second."""
    return [Moment(n / 2, 5.0 + n % 2, 0.0, ahead) for n, ahead in enumerate(people)]


def test_riders_ahead_beat_the_empty_road_behind_them():
    shown = _riding([0.5] * 36 + [0.0] * 14)
    start, end = _plays(shown, today=20.0)
    assert end <= 18.0


def test_the_video_with_the_whole_bunch_shows_more_than_the_one_with_the_cars():
    cars = _riding([0.5] * 40)
    bunch = _riding([0.5] * 20 + [1.6] * 20)
    assert shows_more(bunch, cars, hold=4.0)
    assert not shows_more(cars, bunch, hold=4.0)
    assert not shows_more(cars, cars, hold=4.0)
    assert not shows_more([], cars, hold=4.0) and not shows_more(bunch, [], hold=4.0)


def test_a_motionless_empty_clip_does_not_spend_the_films_spare_time():
    assert _plays(_shown(), today=4.0, longest=12.0) == (4.0, 8.0)


def test_growing_backwards_never_makes_the_shot_open_mid_sentence():
    shown = _shown(always=2.0, faces=[(10, 20, 0.1)])
    start, _ = _plays(shown, today=16.0, longest=6.0, speech=[(11.0, 15.0)])
    assert start >= 15.0
