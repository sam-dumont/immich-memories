"""An adjacent pair of stills can say the same thing even an hour apart."""

import pytest

from tests.test_editorial_final_scene_review import _at, _ids, _review


def _portrait(key, hour, names="Robin (friend)", **changes):
    return _at(key, hour=hour) | {"line": f"Photo | with {names}"} | changes


@pytest.mark.parametrize("star", [True, False])
def test_one_view_of_the_same_people_wins_across_a_pause_in_the_day(star):
    cut = [
        _portrait("path", 11),
        _portrait("path-again", 12, favourite=star),
        _at("beach", hour=13),
    ]
    survivors, record = _review(cut)
    keeper = "path-again" if star else "path"
    assert _ids(survivors) == [keeper, "beach"]
    assert record["removals"][0]["keeper"] == keeper
    assert record["removals"][0]["same_scene"] > 0


def test_a_starred_group_picture_keeps_everyone_in_the_earlier_portrait():
    cut = [
        _portrait("path", 11),
        _portrait("path-again", 12, "Robin (friend); Chris (friend)", favourite=True),
        _at("beach", hour=13),
    ]
    survivors, _ = _review(cut)
    assert _ids(survivors) == ["path-again", "beach"]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({"favourite": True}, {"favourite": True}),
        ({"kind": "video"}, {}),
        ({}, {"kind": "live-motion"}),
        ({"names": "Robin (friend); Chris (friend)"}, {"favourite": True}),
        ({"names": ""}, {"names": ""}),
        ({}, {"story_episode": "another outing"}),
    ],
)
def test_a_pause_still_separates_distinct_moments(first, second):
    cut = [_portrait("path", 11, **first), _portrait("path-again", 12, **second)]
    survivors, _ = _review(cut)
    assert _ids(survivors) == _ids(cut)


def test_the_film_can_come_back_to_the_same_people_after_a_different_view():
    # The favourite and the unstarred portrait are considered before the view between them.
    cut = [
        _portrait("path", 11),
        _at("beach", hour=12),
        _portrait("path-again", 13, favourite=True),
    ]
    survivors, _ = _review(cut)
    assert _ids(survivors) == _ids(cut)


def test_a_third_view_of_the_same_people_does_not_replace_the_second():
    cut = [_portrait("path", 11), _portrait("path-again", 12), _at("beach", hour=14)]
    offers = [("story", _portrait("path-third", 13)), ("story", _at("kitchen", hour=13))]
    survivors, record = _review(cut, replacements_for=lambda _shot: offers)
    assert _ids(survivors) == ["path", "kitchen", "beach"]
    assert record["removals"][0]["replacement"] == "kitchen"


def test_an_explicit_picture_stays_beside_a_favourite_even_when_their_scene_matches():
    cut = [_portrait("path", 11), _portrait("path-again", 12, favourite=True)]
    survivors, _ = _review(cut, protected_asset_ids=["path"])
    assert _ids(survivors) == _ids(cut)
