"""What may stand in a group of a film about one event, and in which order it is picked."""

from __future__ import annotations

import json
import math
import random
from dataclasses import replace
from datetime import date, datetime, timedelta

import numpy as np
import pytest

from immich_memories.analysis.dynamic.many_pictures import _picked_from_one_event
from immich_memories.analysis.structure.group_material import (
    SCENERY,
    STRANGERS,
    ExtraPicture,
    FilmPhoto,
    GroupMaterial,
)
from immich_memories.analysis.structure.pictures_shown import PicturesShown
from immich_memories.api.models import Person
from immich_memories.planning.one_event import is_one_event
from tests.editorial_film_fixtures import Day
from tests.test_extra_pictures import GROUP_MATERIAL, beside, film, film_source, library

_NOON = datetime(2030, 5, 4, 12)


def _alike(similarity: float) -> np.ndarray:
    return np.array([similarity, math.sqrt(1 - similarity**2)])


def test_pictures_that_look_alike_have_the_same_scene():
    prints = {"a": _alike(1.0), "b": _alike(0.7), "c": _alike(0.1), "d": None}
    shown = PicturesShown(lambda _: "ffffffff00000000", prints.get)
    assert [shown.scene_of(key) for key in "abcd"] == ["a", "a", "c", ""]


@pytest.mark.parametrize(
    ("likeness", "digest", "alike", "copies"),
    [
        (0.64, "far", False, False),
        (0.65, "far", True, False),
        (0.95, "far", True, False),
        (0.10, "near", True, False),
        (0.89, "near", True, False),
        (0.90, "near", True, True),
        # Without a scene print only the preview can tell.
        (None, "far", False, False),
        (None, "near", True, True),
    ],
)
def test_two_days_at_one_place_look_alike_and_only_a_copy_is_one(likeness, digest, alike, copies):
    prints = {"one": _alike(1.0), "other": None if likeness is None else _alike(likeness)}
    hashes = {"one": "0" * 16, "other": {"far": "ffffffff00000000", "near": "0" * 15 + "7"}[digest]}
    shown = PicturesShown(hashes.get, prints.get)

    assert shown.alike("one", "other") is alike
    assert shown.one_picture("one", "other") is copies
    shown.add("one")
    assert shown.repeats("other") is alike


@pytest.mark.parametrize(
    ("product", "days", "event"),
    [
        ("special_day", 1, True),
        ("album", 1, True),
        ("album", 2, True),
        ("album", 3, False),
        ("trip", 1, False),
        ("monthly_highlights", 1, False),
    ],
)
def test_a_special_day_or_a_short_album_is_one_event_and_nothing_else_is(product, days, event):
    assert is_one_event(product, {date(2030, 5, 1 + n) for n in range(days)}) is event


@pytest.fixture
def one_day(tmp_path, monkeypatch):
    def made(path, _days, **kept):
        return film_source(path, [Day(date(2030, 5, 4), "Race day", moments=6)], **kept)

    monkeypatch.setattr("tests.test_extra_pictures.film_source", made)
    return library(tmp_path, pictures=6, product="special_day")


def test_the_film_of_one_day_says_so_and_names_each_picture_s_scene(one_day):
    order = {asset_id: n for n, asset_id in enumerate(sorted(one_day.assets))}

    cut = film(one_day, scene_print=lambda key: np.eye(len(order))[order[key]])
    found = cut.plan[GROUP_MATERIAL]

    assert found["one_event"]
    assert len(found["extras"]) >= 5
    rows = (*found["photos"], *found["extras"])
    assert all(row["view"] == row["asset_id"] for row in rows)
    assert GroupMaterial.from_record(json.loads(json.dumps(found))).as_record() == found


def test_any_other_film_s_record_says_nothing_of_scenes_or_events(tmp_path):
    source = library(tmp_path)
    order = {asset_id: n for n, asset_id in enumerate(sorted(source.assets))}
    found = film(source, scene_print=lambda key: np.eye(len(order))[order[key]])
    rows = found.plan[GROUP_MATERIAL]
    assert "one_event" not in rows
    assert rows["extras"]
    assert not any("view" in row for row in (*rows["photos"], *rows["extras"]))


def _extra(number: int, seconds: float, **changed) -> ExtraPicture:
    row = ExtraPicture(
        f"extra-{number}", _NOON + timedelta(seconds=seconds), "", 1, "shot", "moment", "",
        False, 0.5, "landscape",
    )  # fmt: skip
    return replace(row, **changed)


def _photo(seconds: float = -9999.0, **changed) -> FilmPhoto:
    taken = _NOON + timedelta(seconds=seconds)
    return replace(FilmPhoto("shot", taken, "", 0, 3.5, False, "landscape"), **changed)


def test_a_group_shows_two_pictures_of_any_twenty_seconds_at_most():
    extras = [_extra(n, 4.0 * n) for n in range(20)]
    picked = _picked_from_one_event(extras, [_photo()], 20)
    times = sorted(row.taken for row in picked)
    assert len(picked) >= 6
    assert all((b - a).total_seconds() >= 20 for a, b in zip(times, times[2:], strict=False))
    # The film's own photo counts too.
    near = _picked_from_one_event([_extra(0, 2), _extra(1, 5)], [_photo(0)], 5)
    assert len(near) == 1


def test_other_places_come_first_then_stars_then_the_better_picture():
    places = [_extra(n, 600.0 * n, quality=0.1) for n in range(4)]
    again = [_extra(10 + n, 600.0 * n + 60, quality=0.9) for n in range(4)]
    star = _extra(20, 660.0 + 60, starred=True, quality=0.0)
    offered = [*again, star, *places]
    random.Random(3).shuffle(offered)

    picked = _picked_from_one_event(offered, [_photo()], 9)

    # One of each place before a second one of any, and the star before the sharper ones there.
    first = {row.asset_id for row in picked[:4]}
    assert first == {"extra-20", "extra-10", "extra-12", "extra-13"}
    assert picked[0] is star
    assert len(picked) == 9


def test_a_concert_never_fills_a_group_with_the_same_stage():
    stage = [_extra(n, 900.0 * n, view="stage") for n in range(12)]
    crowd = [_extra(20 + n, 900.0 * n + 300, view="crowd") for n in range(2)]
    picked = _picked_from_one_event([*stage, *crowd], [_photo(view="stage")], 12)
    assert [row.view for row in picked].count("stage") == 2
    assert [row.view for row in picked].count("crowd") == 2


def test_one_picture_of_empty_scenery_is_enough():
    views = [_extra(n, 900.0 * n, who=SCENERY) for n in range(4)]
    assert len(_picked_from_one_event(views, [_photo()], 4)) == 1


@pytest.mark.parametrize("known", [True, False])
def test_who_comes_back_in_the_film_goes_before_people_nobody_named(one_day, known):
    cut = film(one_day).plan["carriers"]
    shown = [row["asset_id"] for row in cut]
    left = sorted(set(one_day.assets) - set(shown))
    runner, other, friend = Person(id="r"), Person(id="o"), Person(id="f", name="Robin")
    for asset_id in shown:
        one_day.assets[asset_id].people = [runner] if known else []
    for number, asset_id in enumerate(left):
        one_day.assets[asset_id].people = [[other], [other, runner], [friend], []][number % 4]

    found = beside(one_day, cut)["extras"]

    strangers = {row["asset_id"] for row in found if row["who"] == STRANGERS}
    assert len(found) >= 5
    # Nobody is refused for it, and where nobody comes back nothing changes.
    assert strangers == ({row["asset_id"] for row in found} & set(left[::4]) if known else set())


def test_strangers_come_after_all_others_and_still_come():
    strangers = [_extra(n, 900.0 * n, who=STRANGERS, quality=0.9) for n in range(3)]
    others = [_extra(10 + n, 2700.0 + 60 * n, quality=0.1) for n in range(2)]
    star = _extra(20, 9000.0, who=STRANGERS, starred=True)
    picked = _picked_from_one_event([*strangers, *others, star], [_photo()], 6)
    assert {row.asset_id for row in picked[:3]} == {"extra-10", "extra-11", "extra-20"}
    assert len(picked) == 6
