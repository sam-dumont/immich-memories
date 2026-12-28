"""Where a film shows its person through time, and that nothing else of the film moves for it."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from itertools import pairwise

import pytest

from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.many_pictures import COMES, ManyPictures
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import AFTER, BEFORE, GROUP, Unit
from immich_memories.analysis.structure.group_material import ExtraPicture, GroupMaterial, PersonRun
from immich_memories.processing.group_grids import ONE_PERSON
from tests.test_many_pictures import _FIRST_DAY, _film, _starts


def _run(days: list[int], name: str = "run") -> PersonRun:
    pictures = tuple(
        ExtraPicture(
            f"{name}-{day}",
            _FIRST_DAY + timedelta(days=day, hours=6),
            "",
            day + 1,
            f"shot-{day}",
            "period",
            "",
            False,
            0.5,
            "portrait",
        )
        for day in days
    )
    return PersonRun(pictures, ((0.4, 0.2, 0.6, 0.8),) * len(days))


def _with(cut, *runs):
    return replace(cut, material=replace(cut.material, person_runs=runs))


def _planned(cut, orientation: str = "portrait") -> tuple[Unit, ...]:
    return DynamicStep(cut.seed, (ManyPictures(orientation),), cut.material).plan(cut).units


def test_a_wide_film_has_its_groups_and_no_run_of_one_person():
    for seed in range(12):
        plain, cut = _film(seed=seed), _with(_film(seed=seed), _run([2, 15, 30]))
        assert _planned(cut, "landscape") == _planned(plain, "landscape") != ()


def _shown(units) -> list[Unit]:
    return [unit for unit in units if unit.effect == ONE_PERSON]


def test_it_stands_where_its_last_picture_was_taken_instead_of_another_group():
    found = 0
    for seed in range(12):
        plain, cut = _film(seed=seed), _with(_film(seed=seed), _run([2, 15, 30]))
        units = _planned(cut)
        assert len([u for u in units if u.kind == GROUP]) <= len(_planned(plain))
        for unit in _shown(units):
            found += 1
            assert (unit.chosen, unit.at, unit.anchor) == ((), BEFORE, "shot-31")
            assert unit.extra == ("run-2", "run-15", "run-30")
            assert [row.enters for row in unit.pictures] == [0, 2, 3]
            assert unit.beats == 5
    assert found >= 6


def test_wherever_its_place_is_the_groups_stay_as_far_apart():
    shown, apart = 0, []
    for day in range(16, 50):
        cut = _with(_film(seed=day % 5), _run([1, 9, day]))
        units = _planned(cut)
        shown += len(_shown(units))
        starts = _starts(cut)
        assert len(starts) >= 5 and starts[0] >= 6
        apart += [b - a for a, b in pairwise(starts)]
    assert shown >= 30
    assert sum(33 <= gap <= 48 for gap in apart) >= 0.85 * len(apart), sorted(apart)


def test_stars_and_the_order_of_the_shots_stay_when_the_groups_move_for_a_run():
    starred, moved = tuple(range(0, 60, 2)), 0
    for day in range(16, 50):
        plain = _film(starred=starred, seed=day % 5)
        cut = _with(plain, _run([1, 9, day]))
        units = _planned(cut)
        if not _shown(units):
            continue
        moved += [u for u in units if u.effect != ONE_PERSON] != list(_planned(plain))
        assert not any(row.starred for unit in units for row in unit.pictures)
        # Every shot is in the film once, in its order, on its own or in a group.
        film = fit_units(cut, units, 0.6)
        shots = [
            row.asset_id
            for step in film.sequence
            for row in step.unit.pictures
            if row.asset_id.startswith("shot-")
        ]
        assert shots == [shot.asset_id for shot in cut.shots]
    assert moved >= 10


def test_a_run_without_a_place_anywhere_moves_nothing():
    for seed in range(12):
        plain = _film(seed=seed)
        # Taken after the film's last shot, so it stands before none.
        assert _planned(_with(plain, _run([57, 64, 71]))) == _planned(plain)


def test_a_film_shows_one_run_the_best_that_has_a_place():
    for seed in range(12):
        cut = _with(
            _film(seed=seed), *(_run([1, 12, day], f"at-{day}") for day in range(20, 56, 4))
        )
        (unit,) = _shown(_planned(cut))
        assert unit.beats == 5


def test_it_closes_a_month_and_never_stands_behind_its_card():
    for seed in range(12):
        plain = _film(seed=seed)
        (unit,) = _shown(
            _planned(_with(plain, *(_run([1, 12, day], f"at-{day}") for day in range(20, 56))))
        )
        last = int(unit.extra[-1].split("-")[1])
        card = f"month_divider_{(_FIRST_DAY + timedelta(days=last + 1)):%Y_%m}"
        carded = _film(seed=seed, cards={last + 1: card})
        units = _shown(_planned(_with(carded, _run([1, 12, last], f"at-{last}"))))
        for one in units:
            # Its day may be the first of the card's month: then it has no place there.
            assert (one.at, one.anchor) == (AFTER, f"shot-{last}")


def test_its_pictures_are_in_no_other_group():
    for seed in range(12):
        cut = _film(seed=seed)
        mine = [
            e
            for e in cut.material.extras
            if e.asset_id in {"extra-3-1", "extra-15-1", "extra-30-1"}
        ]
        run = PersonRun(tuple(sorted(mine, key=lambda e: e.taken)), ((0.4, 0.2, 0.6, 0.8),) * 3)
        shown = [key for unit in _planned(_with(cut, run)) for key in unit.extra]
        assert len(shown) == len(set(shown))


def test_a_picture_from_before_the_film_or_after_its_place_is_refused():
    cut = _film()
    films = (_with(_film(seed=seed), _run([2, 15, 30])) for seed in range(12))
    unit = next(unit for film in films for unit in _shown(_planned(film)))
    early = replace(unit.pictures[0], taken_at=(_FIRST_DAY - timedelta(days=9)).isoformat())
    late = replace(unit.pictures[-1], taken_at=(_FIRST_DAY + timedelta(days=40)).isoformat())
    for pictures in ((early, *unit.pictures[1:]), (*unit.pictures[:-1], late)):
        moved = replace(unit, pictures=pictures, beats=None)
        assert not fit_units(cut, (), 0.6, proposed=(moved,)).effects


def test_a_short_film_keeps_its_groups_for_its_own_days():
    cut = _with(_film(10), _run([1, 4, 7]))
    assert not _shown(_planned(cut))


def test_a_run_that_loses_pictures_is_shown_with_three_and_never_with_two():
    cut = _with(_film(), _run([1, 8, 15, 22, 30]))
    units = [u for s in range(12) for u in _shown(_planned(replace(cut, seed=s)))]
    assert max(len(unit.pictures) for unit in units) == 5
    for unit in units:
        assert [n.pictures for n in unit.needs] == list(range(len(unit.pictures), 2, -1))
        assert list(unit.options[COMES]) == list(range(2, len(unit.pictures) + 1))


def test_the_plan_keeps_its_runs():
    material = GroupMaterial(person_runs=(_run([2, 15, 30]),))
    assert GroupMaterial.from_record(material.as_record()) == material


@pytest.mark.parametrize("gone", ["run-2", "run-30"])
def test_a_run_goes_with_any_of_its_pictures(gone):
    assert GroupMaterial(person_runs=(_run([2, 15, 30]),)).without({gone}).person_runs == ()


def test_a_run_that_ends_where_it_has_no_place_ends_earlier():
    shown = 0
    for seed in range(12):
        plain = _film(seed=seed)
        for unit in _shown(_planned(_with(plain, _run([1, 12, 20, 29, 38, 47])))):
            # The film's last shot is of day 59: nothing comes after it.
            days = [int(key.split("-")[1]) for key in unit.extra]
            (shorter,) = _shown(_planned(_with(plain, _run([*days, 59]))))
            assert shorter.extra == unit.extra
            shown += 1
    assert shown >= 6
