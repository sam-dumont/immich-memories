"""What a group may take from the film, and the extra pictures offered around it."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from immich_memories.analysis.structure.group_material import (
    ExtraPicture,
    GroupMaterial,
    Theme,
    movable_photos,
)
from tests.test_editorial_source_route import photo

START = datetime(2030, 5, 1, 9, tzinfo=UTC)


def cut_of(*kinds):
    """A film of one shot a day, each with a moment of its own, in rows as selection writes them:
    a shot names its screen even when it has it to itself (`record_slot_repeats`)."""
    assets = {f"shot-{n}": photo(f"shot-{n}", at=START + timedelta(n)) for n in range(len(kinds))}
    rows = [
        {
            "asset_id": asset_id, "members": [asset_id], "seconds": 4.0, "kind": kind,
            "slot": [asset_id],
        }
        for asset_id, kind in zip(assets, kinds, strict=True)
    ]  # fmt: skip
    return rows, assets, {asset_id: f"moment-{asset_id}" for asset_id in assets}


def ids(pictures):
    return [picture.asset_id for picture in pictures]


def extra(name, day, moment="", **fields):
    values = {
        "after": 1, "beside": "shot-1", "purpose": "period", "who": "", "starred": False,
        "quality": 1.0, "shape": "portrait",
    }  # fmt: skip
    return ExtraPicture(name, START + timedelta(day), moment, **(values | fields))


def vetted(*names):
    """What a film's search let through: these pictures."""
    return GroupMaterial(extras=tuple(extra(name, 0) for name in names))


def test_a_video_or_a_photo_that_shares_its_screen_may_not_move():
    kinds = ("still", "video", "live-motion", "live-still", "still", "still", "still")
    cut, assets, moments = cut_of(*kinds)
    cut[4]["slot"] = ["shot-4", "shot-5"]
    cut[5]["slot"] = ["shot-4", "shot-5"]

    assert ids(movable_photos(cut, assets, moments)) == ["shot-0", "shot-3", "shot-6"]


@pytest.mark.parametrize(
    ("kind", "heard", "may"),
    [
        ("live-motion", {"speech_regions": []}, True),
        ("live-motion", {"speech_regions": [[0.4, 1.9]]}, False),
        # Its sound couldn't be checked: somebody may be speaking.
        ("live-motion", {}, False),
        ("video", {"speech_regions": []}, False),
    ],
)
def test_a_live_photo_that_plays_may_move_when_nobody_speaks_in_it(kind, heard, may):
    cut, assets, moments = cut_of("still", kind)
    cut[1] |= heard

    offered = ids(movable_photos(cut, assets, moments))

    assert offered == (["shot-0", "shot-1"] if may else ["shot-0"])


def test_a_starred_photo_is_offered_after_every_other():
    cut, assets, moments = cut_of(*["still"] * 5)
    assets["shot-1"].is_favorite = True

    offered = movable_photos(cut, assets, moments)

    assert ids(offered) == ["shot-0", "shot-2", "shot-3", "shot-4", "shot-1"]
    assert [photo.position for photo in offered] == [0, 2, 3, 4, 1]
    assert [photo.starred for photo in offered] == [False] * 4 + [True]


@pytest.mark.parametrize(
    ("size", "shape"),
    [((30, 40), "portrait"), ((40, 30), "landscape"), ((9, 9), "square"), ((0, 0), "unknown")],
)
def test_a_photo_says_which_way_it_stands(size, shape):
    cut, assets, moments = cut_of("video", "still")
    assets["shot-1"].width, assets["shot-1"].height = size

    assert [photo.shape for photo in movable_photos(cut, assets, moments)] == [shape]


@pytest.fixture
def offer():
    cut, assets, moments = cut_of(*["still"] * 6)
    extras = (extra("best", 2, "moment-shot-2"), extra("other", 4), extra("late", 30))
    return GroupMaterial(
        movable_photos(cut, assets, moments), extras, {"repeat": ("copy",)}, ("unread",),
        ties={"shot-2": ("outing 1", "person kit"), "best": ("person kit",)},
    )  # fmt: skip


def test_only_a_picture_that_passed_the_checks_may_be_shown(offer):
    answers = {key: offer.why_not(key) for key in ("best", "copy", "unread", "nowhere", "shot-2")}

    assert answers == {
        "best": None,
        "copy": "repeat",
        "unread": "not looked at",
        "nowhere": "unknown",
        "shot-2": "unknown",
    }


def test_what_a_unit_took_is_no_longer_on_offer(offer):
    left = offer.without({"shot-2", "best"})

    assert ids(left.photos) == ["shot-0", "shot-1", "shot-3", "shot-4", "shot-5"]
    assert ids(left.extras) == ["other", "late"]


def test_the_offer_comes_back_whole_from_the_run_s_record(offer):
    assert GroupMaterial.from_record(json.loads(json.dumps(offer.as_record()))) == offer


@pytest.fixture
def with_a_theme(offer):
    """A picture of the lake that looks like one the other groups may show, and one that doesn't."""
    return replace(
        offer,
        themes=(Theme(("shot-3",), ("lake", "shore")),),
        of_themes=(extra("lake", 8), extra("shore", 9)),
        alike={"lake": ("other",)},
    )


@pytest.mark.parametrize(
    ("taken", "extras", "of_themes"),
    [
        ("lake", ["best", "late"], ["shore"]),
        ("shore", ["best", "other", "late"], ["lake"]),
        ("other", ["best", "late"], ["shore"]),
        ("best", ["other", "late"], ["lake", "shore"]),
    ],
)
def test_of_two_that_look_alike_only_one_is_shown(with_a_theme, taken, extras, of_themes):
    left = with_a_theme.without({taken})

    assert (ids(left.extras), ids(left.of_themes)) == (extras, of_themes)


def test_what_a_theme_may_show_comes_back_from_the_record(with_a_theme):
    record = json.loads(json.dumps(with_a_theme.as_record()))

    assert GroupMaterial.from_record(record) == with_a_theme
    assert with_a_theme.why_not("lake") is None


def test_the_record_of_a_film_without_themes_names_none(offer):
    assert not offer.as_record().keys() & {"themes", "of_themes", "alike"}


def test_pictures_are_offered_by_what_they_share_with_the_shots():
    pictures = [extra(name, 1) for name in ("walk", "both", "kit", "nothing")]
    ties = {
        "shot-1": ("outing 1", "person kit"), "shot-2": ("person kit",), "walk": ("outing 1",),
        "both": ("outing 1", "person kit"), "kit": ("person kit",),
    }  # fmt: skip
    material = GroupMaterial(extras=tuple(pictures), ties=ties)

    def offered(*shots):
        return [ids(choice) for choice in material.tied_to(shots, pictures)]

    assert offered("shot-1") == [["walk", "both"], ["both", "kit"]]
    assert offered("shot-1", "shot-2") == [["both", "kit"]]
    assert offered("shot-9") == offered() == []


def test_a_week_is_not_one_outing_but_a_journey_can_span_episodes():
    from tests.test_editorial_alternatives_pool import selection

    chosen = selection([], {})
    broad = {"key": "S1", "episodes": ["D1", "D2"]}
    chosen.story.stories = [broad]
    moments = {"walk": "M1", "bench": "M2", "kitchen": "M3"}
    subjects = chosen.story_of(moments)
    assert subjects["walk"] == subjects["bench"]
    assert subjects["walk"] != subjects["kitchen"]

    broad["trip"] = "One journey"
    assert len(set(chosen.story_of(moments).values())) == 1
