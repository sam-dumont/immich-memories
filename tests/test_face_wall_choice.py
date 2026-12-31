"""A wall of one face through the film's time: whose pictures, how many, and where it stands."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from immich_memories.analysis.dynamic.face_wall import FaceWall
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.many_pictures import APART, AROUND, ManyPictures, starts
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.structure.group_material import GroupMaterial
from immich_memories.api.models import Person
from immich_memories.processing.group_grids import WALL
from immich_memories.processing.group_wall import HEADS
from tests.test_extra_pictures import GROUP_MATERIAL, film, library
from tests.test_face_search import _CLEAR
from tests.test_many_pictures import _film

_HEAD = (0.4, 0.2, 0.6, 0.4)


def _with_faces(cut, on=lambda _extra: True, photos=lambda _photo: True):
    """The film whose pictures show its person's face, on those of these extras and photos."""
    known = [row.asset_id for row in cut.material.extras if on(row)]
    known += [row.asset_id for row in cut.material.photos if photos(row)]
    return replace(cut, material=replace(cut.material, heads=dict.fromkeys(known, _HEAD)))


def _walls(cut, orientation="portrait"):
    makers = (FaceWall(orientation), ManyPictures(orientation))
    plan = DynamicStep(cut.seed, makers, cut.material, orientation=orientation).plan(cut)
    return plan, [unit for unit in plan.units if HEADS in unit.options]


def test_a_film_has_one_wall_of_a_face_from_every_part_of_its_time():
    cut = _with_faces(_film(60, 4))
    plan, [wall] = _walls(cut)
    count = len(wall.pictures)

    assert wall.effect == WALL and count == 20
    first, last = cut.shots[0].taken_at, cut.shots[-1].taken_at
    taken = [cut.material.picture(key).taken for key in wall.extra]
    parts = [int((at - first) / (last - first) * count) for at in taken]
    assert parts == list(range(count - 1))
    # Its photo is from the last part, and every head on it is named.
    assert int(wall.chosen[0].split("-")[1]) >= len(cut.shots) * (count - 1) // count
    assert set(wall.options[HEADS]) == {row.asset_id for row in wall.pictures}
    assert fit_units(cut, plan.units, 0.6).left_out == 0


def test_no_other_group_stands_near_it():
    cut = _with_faces(_film(60, 4))
    plan, [wall] = _walls(cut)
    at = dict(zip((shot.asset_id for shot in cut.shots), starts(cut), strict=False))
    others = [unit for unit in plan.units if unit is not wall and unit.kind == wall.kind]
    assert others
    for unit in others:
        assert abs(at[unit.chosen[0]] - at[wall.chosen[0]]) >= APART - 2 * AROUND


def test_a_part_without_a_face_takes_a_smaller_wall_and_then_none():
    whole = _film(60, 4)
    first, last = whole.shots[0].taken_at, whole.shots[-1].taken_at

    def without(share):
        middle = first + (last - first) / 2
        gap = (last - first) * share / 2
        return _with_faces(whole, lambda row: abs(row.taken - middle) > gap)

    sizes = []
    for share in (0.0, 0.12, 0.5):
        _, walls = _walls(without(share))
        sizes += [len(walls[0].pictures) if walls else 0]
    assert sizes[0] > sizes[1] > sizes[2] == 0


@pytest.mark.parametrize("orientation", ["portrait", "landscape", "square", None])
def test_it_is_a_wall_of_any_film_s_own_sizes(orientation):
    cut = _with_faces(_film(60, 4))
    shape = "landscape" if orientation == "landscape" else "portrait"
    photos = tuple(replace(row, shape=shape) for row in cut.material.photos)
    cut = replace(cut, material=replace(cut.material, photos=photos))
    _, walls = _walls(cut, orientation)
    assert len(walls) == (orientation is not None)


def test_a_film_whose_late_photos_don_t_show_the_face_has_none():
    cut = _with_faces(_film(60, 4), photos=lambda row: row.position < 30)
    assert _walls(cut)[1] == []


def test_a_film_that_knows_nobody_s_face_is_what_it_was():
    cut = _film(60, 4)
    alone = DynamicStep(cut.seed, (ManyPictures("portrait"),), cut.material).plan(cut)
    assert _walls(cut)[0].units == alone.units


def test_the_faces_are_in_the_film_s_record():
    material = _with_faces(_film(6, 2)).material
    kept = GroupMaterial.from_record(material.as_record())
    assert kept.heads == material.heads
    assert "heads" not in replace(material, heads={}).as_record()


def test_faces_from_before_the_film_stay_out():
    cut = _film(60, 4)
    early = replace(
        cut.material.extras[0],
        asset_id="early",
        taken=cut.shots[0].taken_at - timedelta(days=9),
    )
    material = replace(cut.material, extras=(early, *cut.material.extras))
    _, [wall] = _walls(_with_faces(replace(cut, material=material)))
    assert "early" not in wall.extra


class _Eyes:
    """Everybody's face is in the middle, looking at the camera."""

    def ready(self) -> bool:
        return True

    def face(self, asset, person):
        return _HEAD if any(row.id == person for row in asset.people) else None

    def eyes(self, asset, _face):
        return _CLEAR


@pytest.mark.parametrize("name", ["Robin", ""])
def test_the_faces_are_of_whoever_is_on_most_of_the_film_with_or_without_a_name(tmp_path, name):
    source = library(tmp_path)
    for number, asset in enumerate(source.assets.values()):
        asset.width, asset.height = 3000, 4000
        most = Person(id="person-most", name=name)
        asset.people = [Person(id="person-other", name="Kit") if number % 5 == 0 else most]

    material = film(source, eyes=_Eyes(), scene_print=None).plan[GROUP_MATERIAL]

    offered = {row["asset_id"] for row in (*material["extras"], *material["photos"])}
    theirs = {key for key in offered if source.assets[key].people[0].id == "person-most"}
    late = max(row["taken"] for row in material["photos"])
    after = {row["asset_id"] for row in material["extras"] if row["taken"] > late}
    assert theirs - after <= material["heads"].keys() <= theirs
    assert theirs - after


def test_a_film_without_people_or_a_detector_has_no_faces(tmp_path):
    source = library(tmp_path)
    assert "heads" not in film(source, eyes=_Eyes()).plan[GROUP_MATERIAL]
    for asset in source.assets.values():
        asset.people = [Person(id="person-most", name="Robin")]
    assert "heads" not in film(source).plan[GROUP_MATERIAL]
