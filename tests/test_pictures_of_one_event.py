"""What may stand in a group of a film about one event, and in which order it is picked."""

from __future__ import annotations

import json
import math
import random
from dataclasses import replace
from datetime import date, datetime, timedelta
from itertools import pairwise

import numpy as np
import pytest

from immich_memories.analysis.dynamic.group_picks import picked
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
from tests.test_extra_pictures import (
    GROUP_MATERIAL,
    _all_alike,
    beside,
    film,
    film_source,
    library,
    shots,
    usable,
)

_NOON = datetime(2030, 5, 4, 12)


def _alike(similarity: float) -> np.ndarray:
    return np.array([similarity, math.sqrt(1 - similarity**2)])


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


def test_the_film_of_one_day_says_so(one_day):
    order = {asset_id: n for n, asset_id in enumerate(sorted(one_day.assets))}

    cut = film(one_day, scene_print=lambda key: np.eye(len(order))[order[key]])
    found = cut.plan[GROUP_MATERIAL]

    assert found["one_event"]
    assert len(found["extras"]) >= 5
    assert GroupMaterial.from_record(json.loads(json.dumps(found))).as_record() == found


def test_any_other_film_s_record_says_nothing_of_events(tmp_path):
    source = library(tmp_path)
    order = {asset_id: n for n, asset_id in enumerate(sorted(source.assets))}
    found = film(source, scene_print=lambda key: np.eye(len(order))[order[key]])
    rows = found.plan[GROUP_MATERIAL]
    assert "one_event" not in rows
    assert rows["extras"]


def _extra(number: int, seconds: float, **changed) -> ExtraPicture:
    row = ExtraPicture(
        f"extra-{number}", _NOON + timedelta(seconds=seconds), "", 1, "shot", "moment", "",
        False, 0.5, "landscape",
    )  # fmt: skip
    return replace(row, **changed)


def _photo(seconds: float = -9999.0, **changed) -> FilmPhoto:
    taken = _NOON + timedelta(seconds=seconds)
    return replace(FilmPhoto("shot", taken, "", 0, 3.5, False, "landscape"), **changed)


def _picked(extras, most, scenes=None) -> list[ExtraPicture]:
    """What a group of a film of one event shows, with the scene of each picture where known."""

    def likeness(one, other):
        seen, there = (scenes or {}).get(one), (scenes or {}).get(other)
        return None if seen is None or there is None else 0.6 if seen == there else 0.1

    return picked(extras, [_photo()], most, GroupMaterial(one_event=True, likeness=likeness))


def test_without_scene_prints_a_group_never_shows_two_pictures_of_the_same_seconds():
    extras = [_extra(n, 4.0 * n) for n in range(20)]
    times = sorted(row.taken for row in _picked(extras, 20))
    assert len(times) >= 4
    assert all((b - a).total_seconds() >= 20 for a, b in pairwise(times))


def test_pictures_of_the_same_seconds_that_were_compared_may_stand_together():
    extras = [_extra(n, 4.0 * n) for n in range(5)]
    assert (
        len(_picked(extras, 5, {"shot": -1} | {row.asset_id: row.asset_id for row in extras})) == 5
    )


def test_other_moments_come_first_then_stars_then_the_better_picture():
    places = [_extra(n, 600.0 * n, moment=f"m{n}", quality=0.1) for n in range(4)]
    again = [_extra(10 + n, 600.0 * n + 60, moment=f"m{n}", quality=0.9) for n in range(4)]
    star = _extra(20, 720.0, moment="m1", starred=True, quality=0.5)
    offered = [*again, star, *places]
    random.Random(3).shuffle(offered)

    found = _picked(offered, 9)

    # One of each moment before a second one of any, and the star before the sharper ones there.
    assert {row.asset_id for row in found[:4]} == {"extra-20", "extra-10", "extra-12", "extra-13"}
    assert found[0] is star
    assert len(found) == 9


def test_a_concert_never_fills_a_group_with_the_same_stage():
    stage = [_extra(n, 900.0 * n) for n in range(12)]
    crowd = [_extra(20 + n, 900.0 * n + 300) for n in range(2)]
    scenes = {"shot": "stage"} | {row.asset_id: "stage" for row in stage}
    scenes |= {row.asset_id: "crowd" for row in crowd}

    found = [scenes[row.asset_id] for row in _picked([*stage, *crowd], 4, scenes)]

    assert found.count("crowd") == 2


def test_one_picture_of_empty_scenery_is_enough():
    views = [_extra(n, 900.0 * n, who=SCENERY) for n in range(4)]
    assert len(_picked(views, 4)) == 1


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
    found = _picked([*strangers, *others, star], 6)
    assert {row.asset_id for row in found[:3]} == {"extra-10", "extra-11", "extra-20"}
    assert len(found) == 6


@pytest.mark.parametrize(
    ("gap", "similarity", "repeat"), [(1, 0.72, True), (1, 0.4, False), (60, 0.72, False)]
)
def test_a_frame_from_an_event_burst_still_competes_with_the_shot_it_repeats(
    tmp_path, gap, similarity, repeat
):
    source = library(tmp_path, days=1, pictures=8, product="special_day")
    cut = film(source)
    picture, shot = usable(cut)[1], shots(cut)[0][0]
    source.assets[picture].file_created_at = source.assets[shot].file_created_at + timedelta(
        seconds=gap
    )
    scene = _all_alike(source, 0.75, {picture: (shot, similarity)})
    found = beside(source, cut.plan["carriers"], scene_print=scene)

    assert (picture in found["refused"].get("repeat", ())) is repeat
    assert (picture in {row["asset_id"] for row in found["extras"]}) is not repeat


def test_two_shots_of_one_burst_do_not_raise_the_limit_for_the_whole_event(tmp_path):
    source = library(tmp_path, days=1, pictures=8, product="special_day")
    cut = film(source)
    chosen = [key for key, _ in shots(cut)]
    picture = usable(cut)[1]
    scene = _all_alike(source, 0.4, {chosen[1]: (chosen[0], 0.89), picture: (chosen[0], 0.8)})
    source.assets[chosen[1]].file_created_at = source.assets[chosen[0]].file_created_at

    found = beside(source, cut.plan["carriers"], scene_print=scene)

    assert picture in found["refused"]["repeat"]
