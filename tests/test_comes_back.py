"""Revisit one spot on different days, at a photo already near the end of the cut."""

import json
from dataclasses import replace
from datetime import datetime

import pytest

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.group_places import shown_rows
from immich_memories.analysis.dynamic.rules import TIME_PASSES, wall_clock
from immich_memories.analysis.dynamic.step import production_step
from immich_memories.analysis.film.straight_cuts import shot_facts
from immich_memories.analysis.structure.group_material import GroupMaterial
from immich_memories.api.models import ExifInfo, Person
from immich_memories.config.loader import Config
from immich_memories.processing.group_grids import STILLS, UPRIGHT
from immich_memories.timeperiod import DateRange
from tests.test_extra_pictures import library, searched


def _key(day, moment=0):
    return f"d{day - 1:03d}-m{moment}-p0"


def _film(tmp_path, visits=(4, 9, 17, 22), *, gps=True, people=None, last=27, other=(), first=1):
    source = library(tmp_path, days=30, pictures=1)
    for asset in source.assets.values():
        asset.exif_info = None
        asset.width, asset.height = 2160, 3840
        asset.is_favorite = False
    for day in (*visits, last):
        asset = source.assets[_key(day, int(day != last))]
        if gps:
            asset.exif_info = ExifInfo(latitude=-38.0 + day * 0.0002, longitude=-131.5)
        if people:
            asset.people = [Person(id=key, name=key) for key in people(day)]
    for day in other:
        asset = source.assets[_key(day, int(day != 24))]
        asset.exif_info = ExifInfo(latitude=-38.0, longitude=-132.0)
        asset.is_favorite = day == 24

    shots = []
    rows = []
    for day in (first, 5, 8, 11, 14, 18, 24, 27, 30):
        asset = source.assets[_key(day)]
        facts = shot_facts(asset)
        shots.append(
            CutShot(
                asset.id,
                5,
                favourite=asset.is_favorite,
                taken_at=wall_clock(facts.taken_at),
                place=facts.place,
            )
        )
        rows.append({"asset_id": asset.id, "kind": "still", "seconds": 5})
    record = searched(source, rows).as_record()
    material = GroupMaterial.from_record(json.loads(json.dumps(record)))
    assert material.as_record() == record
    assert {_key(day, 1) for day in visits} <= {e.asset_id for e in material.extras}
    span = DateRange(datetime(2030, 5, 1), datetime(2030, 5, 30))
    film = FilmContext(tmp_path, "monthly_highlights", (span,), orientation="portrait")
    step = production_step(Config(effects={"level": "medium"}), film)
    plan = replace(step, material=material).plan(SettledCut(tuple(shots), longest_photo=7))
    return [
        unit
        for unit in plan.units
        if unit.effect == STILLS
        and unit.options.get(TIME_PASSES)
        and unit.key in {_key(last), _key(24)}
    ]


def test_five_visits_in_date_order_end_on_the_films_own_photo(tmp_path):
    [unit] = _film(tmp_path)
    assert unit.extra == tuple(_key(day, 1) for day in (4, 9, 17, 22))
    assert unit.chosen == (_key(27),)
    assert [row.asset_id for row in unit.pictures] == [*unit.extra, *unit.chosen]


def test_four_visits_need_no_filler(tmp_path):
    [unit] = _film(tmp_path, (2, 5, 6))
    assert len(unit.pictures) == 4


def test_an_extra_before_the_film_began_does_not_cost_it_the_other_visits(tmp_path):
    [unit] = _film(tmp_path, (2, 5, 9, 18, 21, 22), first=4)
    assert unit.extra == tuple(_key(day, 1) for day in (5, 9, 18, 21, 22))


@pytest.mark.parametrize(("other", "winner"), [((2, 6, 12, 24), 27), ((2, 6, 12, 19, 24), 24)])
def test_most_days_then_starred_photos_pick_one_spot(tmp_path, other, winner):
    [unit] = _film(tmp_path, other=other)
    assert unit.chosen == (_key(winner),)


@pytest.mark.parametrize("days", [20, 10, 3])
def test_too_frequent_or_too_rare(tmp_path, days):
    assert not _film(tmp_path, tuple(range(2, days + 1)))


def test_no_gps(tmp_path):
    assert not _film(tmp_path, gps=False)


def test_different_people_each_time(tmp_path):
    assert not _film(tmp_path, people=lambda day: (f"person-{day}",))


def test_the_place_counts_even_on_days_with_other_people(tmp_path):
    assert not _film(
        tmp_path, tuple(range(2, 11)), people=lambda day: ("one" if day > 6 else "two",)
    )


def test_six_days_with_the_same_people_in_any_order_all_reach_the_screen(tmp_path):
    [unit] = _film(
        tmp_path, (2, 6, 9, 17, 22), people=lambda d: ("a", "b") if d % 2 else ("b", "a")
    )
    assert shown_rows(unit, UPRIGHT) == list(range(6))


def test_the_film_photo_must_be_in_the_last_third(tmp_path):
    assert not _film(tmp_path, (2, 3, 5), last=8)
