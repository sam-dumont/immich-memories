"""Where a film about somebody runs through their face, and how long that takes."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, timedelta
from itertools import pairwise

import pytest

from immich_memories.analysis.dynamic.face_passage import FacePassage
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.many_pictures import ManyPictures
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.structure.group_material import (
    ExtraPicture,
    FacesInTime,
    GroupMaterial,
)
from immich_memories.processing.face_run import FACE_RUN, FACES, Face
from tests.test_many_pictures import _FIRST_DAY, _film

_FACE = Face(((0.4, 0.4), (0.6, 0.41)), 0.5, (8.0, 12.0))


def _faces(count: int, last: int = 55) -> FacesInTime:
    pictures = tuple(
        ExtraPicture(
            f"face-{n:02}",
            _FIRST_DAY + timedelta(days=(last - 1) * n / count, hours=5),
            "",
            0,
            "shot-0",
            "period",
            "",
            False,
            0.5,
            "portrait",
        )
        for n in range(count)
    )
    names = [*(row.asset_id for row in pictures), f"shot-{last}"]
    return FacesInTime(pictures, f"shot-{last}", dict.fromkeys(names, _FACE))


def _planned(cut):
    makers = (FacePassage(), ManyPictures("portrait"))
    return DynamicStep(cut.seed, makers, cut.material).plan(cut)


def _with(cut, run):
    return replace(cut, material=replace(cut.material, faces=run))


def test_the_faces_run_as_fast_as_approved_and_open_onto_the_films_own_photo():
    cut = _with(_film(shots=150), _faces(52))
    [run] = [unit for unit in _planned(cut).units if unit.effect == FACE_RUN]
    assert run.chosen == ("shot-55",) and len(run.extra) == 52
    # 53 faces in 13 beats, then the photo for 9: as in the film it was approved in.
    assert run.pictures[-1].enters == 13
    assert 20 <= run.beats <= 22
    assert set(run.options[FACES]) == {row.asset_id for row in run.pictures}


def test_every_shot_stays_in_its_place_and_a_star_is_named():
    cut = _with(_film(shots=150, starred=(55,)), _faces(52))
    plan = _planned(cut)
    shown = [
        row.asset_id
        for step in fit_units(cut, plan.units, 0.6).sequence
        for row in step.unit.pictures
        if row.asset_id.startswith("shot-")
    ]
    assert shown == [shot.asset_id for shot in cut.shots]
    [run] = [unit for unit in plan.units if unit.effect == FACE_RUN]
    assert run.pictures[-1].starred


def test_a_short_film_takes_as_many_evenly_spaced_faces_as_fit():
    cut = _with(_film(shots=8, extras_a_day=0, starred=(5,)), _faces(42, last=5))
    plan = _planned(cut)
    [run] = [unit for unit in plan.units if unit.effect == FACE_RUN]
    # At 16 beats there is room for 34 faces. A 35th would take another beat.
    assert len(run.extra) == 34
    assert run.extra[0] == "face-00" and run.extra[-1] == "face-41"
    assert run.chosen == ("shot-5",) and run.pictures[-1].starred
    indices = [int(name.removeprefix("face-")) for name in run.extra]
    assert all(1 <= b - a <= 2 for a, b in pairwise(indices))
    fitted = fit_units(cut, plan.units, plan.beat_seconds)
    assert [key for row in fitted.sequence for key in row.shots] == [
        shot.asset_id for shot in cut.shots
    ]


@pytest.mark.parametrize(
    ("shots", "faces", "shown"),
    [(150, 52, [52]), (10, 52, [49]), (6, 52, []), (8, 24, [24]), (8, 23, [])],
)
def test_the_film_takes_as_many_faces_as_fit_but_never_fewer_than_24(shots, faces, shown):
    cut = _with(_film(shots=shots, extras_a_day=0), _faces(faces, last=shots - 3))
    assert [len(unit.extra) for unit in _planned(cut).units if unit.effect == FACE_RUN] == shown


def test_faces_from_before_the_films_first_shot_stay_out_of_the_run():
    run = _faces(52)
    # A photo has the time zone it was taken in; the film's shots have none.
    zoned = [replace(row, taken=row.taken.replace(tzinfo=UTC)) for row in run.pictures]
    run = replace(run, pictures=tuple(zoned))
    first_day = _FIRST_DAY.replace(tzinfo=UTC)
    early = [replace(row, taken=first_day - timedelta(days=5)) for row in run.pictures[:2]]
    cut = _with(_film(shots=150), replace(run, pictures=(*early, *run.pictures[2:])))
    [unit] = [unit for unit in _planned(cut).units if unit.effect == FACE_RUN]
    assert unit.extra == tuple(row.asset_id for row in run.pictures[2:])


def test_there_is_no_run_under_a_card():
    cut = _with(_film(shots=150, cards={55: "MARCH"}), _faces(52))
    assert not [unit for unit in _planned(cut).units if unit.effect == FACE_RUN]


def test_a_face_that_was_not_checked_is_not_shown():
    run = _faces(52)
    cut = _with(_film(shots=150), run)
    unchecked = replace(cut.material, faces=replace(run, pictures=run.pictures[1:]))
    [unit] = list(FacePassage().units(cut))[:1]
    step = DynamicStep(1, (_Proposes(unit),), unchecked)
    assert step.plan(cut).units == ()


class _Proposes:
    switch = None
    extra_pictures = ()

    def __init__(self, unit) -> None:
        self._unit = unit

    def units(self, _cut):
        return [self._unit]


def test_the_plan_keeps_what_it_found():
    material = GroupMaterial(faces=_faces(30))
    assert GroupMaterial.from_record(json.loads(json.dumps(material.as_record()))) == material
