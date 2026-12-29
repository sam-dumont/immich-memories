"""Which movement of heads is an action, and where it peaks."""

import pytest

from immich_memories.analysis.clips.head_moves import HeadMove
from immich_memories.analysis.clips.peak_action import action_in


def _moves(speed, height=lambda _: 0.1, pictures=50, seen=lambda _: True, who=0):
    return [
        HeadMove(who, n, speed(n / 10), height(n / 10), 0.5, 0.5)
        for n in range(pictures)
        if seen(n)
    ]


def test_somebody_who_runs_past_peaks_at_their_fastest():
    action = action_in(_moves(lambda t: 4 - abs(t - 3.2)), 50)

    assert action is not None
    assert action.peaks == pytest.approx(3.2)
    assert action.begins < action.peaks


def test_somebody_who_comes_up_to_the_camera_peaks_where_they_arrive():
    nearer = _moves(lambda _: 2.5, lambda t: 0.05 + 0.1 * min(t, 2.5))

    action = action_in(nearer, 50)

    assert action.peaks == pytest.approx(2.2, abs=0.2)
    assert action.strength > action_in(_moves(lambda _: 2.5), 50).strength


@pytest.mark.parametrize(
    "moves",
    [
        [],
        _moves(lambda _: 1.0),
        _moves(lambda t: 6.0 if 2 <= t < 2.8 else 0.3),
        _moves(lambda _: 4.0, seen=lambda n: n % 3 == 0),
        _moves(lambda _: 4.0, pictures=15),
    ],
    ids=["nobody", "a walk", "a turn of the head", "hardly seen", "too short"],
)
def test_what_does_not_last_is_no_action(moves):
    assert action_in(moves, 50) is None


def test_the_fastest_head_of_a_group_counts():
    crowd = [*_moves(lambda _: 0.2), *_moves(lambda _: 3.0, who=1)]

    assert action_in(crowd, 50) is not None


def test_people_who_pass_one_after_the_other_are_not_one_person_running():
    """A queue: each is in the picture for a second, the next one nearer than the last."""
    queue = [
        move
        for who in range(5)
        for move in _moves(
            lambda _: 4.0,
            lambda _, who=who: 0.05 + 0.05 * who,
            seen=lambda n, who=who: n // 10 == who,
            who=who,
        )
    ]

    assert action_in(queue, 50) is None


def test_somebody_larger_in_the_way_does_not_bring_a_runner_nearer():
    runner = _moves(lambda _: 3.0, lambda _: 0.05)
    passer_by = _moves(lambda _: 0.3, lambda _: 0.3, seen=lambda n: n > 20, who=1)

    assert action_in([*runner, *passer_by], 50) == action_in(runner, 50)


def test_a_part_shorter_than_an_action_has_none():
    assert action_in(_moves(lambda _: 4.0, pictures=15), 15) is None
