"""The stills of small things a film can show together, never at the cost of a shot."""

import json
from dataclasses import replace

import pytest

from immich_memories.analysis.audience.shareability import FlagRow
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.rules import TIME_PASSES
from immich_memories.analysis.dynamic.step import production_step
from immich_memories.analysis.structure.group_material import GroupMaterial
from immich_memories.api.models import ExifInfo, Person
from immich_memories.config.loader import Config
from immich_memories.processing.group_grids import STILLS
from tests.test_extra_pictures import caption, forget_head, heads, library, on_a_nas, searched


def _trip(tmp_path, dates=(0, 0, 1, 2), *, product="trip"):
    source = library(tmp_path, product=product, days=max(dates) + 1, pictures=7)
    for asset in source.assets.values():
        asset.width, asset.height = 1920, 1080
        asset.exif_info = ExifInfo(model="Own")
    rows = [
        {"asset_id": key, "kind": "still", "seconds": 5}
        for key in source.assets
        if key.endswith("-p0")
    ]
    objects = []
    for index, day in enumerate(dates, 1):
        key = f"d{day:03d}-m0-p{index}"
        kind = "meaningful_record" if index % 2 else "lone_everyday_object"
        heads(source, key, frame_kind=kind, people="none")
        caption(source, key, "A painted bowl on a table.")
        objects.append(key)
    # This one cannot stand on its own, even if the other facts would allow it.
    source.annotations[objects[0]] += " | DARK"
    return source, rows, objects


def _runs(source, rows):
    def shot(row):
        asset = source.assets[row["asset_id"]]
        return CutShot(
            asset.id,
            row["seconds"],
            favourite=asset.is_favorite,
            taken_at=asset.local_taken_at.replace(tzinfo=None),
        )

    cut = SettledCut(tuple(map(shot, rows)), longest_photo=7)
    context = FilmContext(
        source.artifact_dir, source.case.product, source.case.ranges, orientation="landscape"
    )
    step = production_step(Config(effects={"level": "medium"}), context)
    record = searched(source, rows).as_record()
    material = GroupMaterial.from_record(json.loads(json.dumps(record)))
    assert material.as_record() == record
    plan = replace(step, material=material).plan(cut)
    return [u for u in plan.units if u.effect == STILLS and u.options.get(TIME_PASSES)]


def test_four_objects_over_three_days_end_on_a_later_film_photo(tmp_path):
    source, rows, objects = _trip(tmp_path)
    [unit] = _runs(source, rows)
    assert list(unit.extra) == objects
    assert unit.chosen == (rows[-1]["asset_id"],)
    assert [pic.asset_id for pic in unit.pictures] == [*objects, *unit.chosen]


def test_distinct_pictures_can_share_the_same_time(tmp_path):
    source, rows, objects = _trip(tmp_path, (0, 0, 1))
    source.assets[objects[1]].file_created_at = source.assets[objects[0]].file_created_at
    [unit] = _runs(source, rows)
    assert list(unit.extra) == objects


def test_one_evening_with_earlier_material_from_the_month_stays_one_evening(tmp_path):
    source, rows, _ = _trip(tmp_path, (0, 0, 1, 2))
    assert not _runs(source, rows[-2:])


@pytest.mark.parametrize("starred", [False, True])
def test_only_the_eligible_still_survives_the_extra_picture_checks(tmp_path, starred):
    source, rows, (ok, screen, paper, person, other, held) = _trip(tmp_path, (0, 0, 0, 1, 1, 2))
    for key in (screen, paper, person, other, held):
        source.assets[key].is_favorite = starred
    source.annotations[screen] += " | screen=yes"
    source.annotations[paper] += " | document=table"
    source.assets[person].people = [Person(id="visitor")]
    source.assets[other].exif_info = ExifInfo(model="Guest")
    source.shareability_flags[held] = (FlagRow(held, "never_auto", "", "owner"),)

    material = searched(source, rows)
    assert ok in material.refused["weak"]
    assert [row.asset_id for row in material.things] == [ok]
    assert material.without({ok}).things == ()


def test_a_caption_or_disallowed_audience_still_rules_out_a_weak_photo(tmp_path):
    source, rows, (seen, private, flagged, ok) = _trip(tmp_path)
    caption(source, seen, "A woman carrying a bowl.")
    heads(source, private, venue="bedroom")
    assert [row.asset_id for row in searched(source, rows).things] == [flagged, ok]
    shared = on_a_nas(source, audience="shareable")
    heads(shared, seen, uncovered_person="yes")
    shared.shareability_flags[flagged] = (FlagRow(flagged, "review", "", "owner"),)
    assert [row.asset_id for row in searched(shared, rows).things] == [ok]


@pytest.mark.parametrize("dates", [(0, 1), (0, 0, 0, 0)])
def test_two_objects_or_one_evening_are_not_enough(tmp_path, dates):
    source, rows, _ = _trip(tmp_path, dates)
    assert not _runs(source, rows)


def test_nothing_without_frame_kinds(tmp_path):
    source, rows, objects = _trip(tmp_path)
    for key in objects:
        forget_head(source, key, "frame_kind")
    assert not _runs(source, rows)


def test_a_longer_period_can_show_at_most_five_from_at_least_two_days(tmp_path):
    source, rows, objects = _trip(tmp_path, (0, 0, 0, 0, 0, 1), product="monthly_highlights")
    [unit] = _runs(source, rows)
    assert len(unit.extra) == 5
    assert set(unit.extra) <= set(objects)
    assert objects[-1] in unit.extra


def test_three_fit_when_five_would_make_the_film_too_long(tmp_path):
    source, rows, objects = _trip(tmp_path, (0, 0, 0, 1, 1))
    for row in rows:
        row["seconds"] = 4
    [unit] = _runs(source, rows)
    assert len(unit.extra) == 3
    assert unit.extra[0] == objects[0]
    assert unit.extra[-1] == objects[-1]
