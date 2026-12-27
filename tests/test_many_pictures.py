"""Where walls and mosaics go in a film, what they show, and that a film may go without."""

from __future__ import annotations

import random
import statistics
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import pairwise, product
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.looks import ShotLook
from immich_memories.analysis.dynamic.many_pictures import (
    CLOSES,
    OPENS,
    SHOWN,
    SPARE,
    ManyPictures,
    _picked,
)
from immich_memories.analysis.dynamic.shared_joins import shared_joins
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import GROUP, JOIN, Unit
from immich_memories.analysis.structure.group_material import (
    ExtraPicture,
    FilmPhoto,
    GroupMaterial,
)
from immich_memories.processing.group_grids import MOSAIC, WALL

_FIRST_DAY = datetime(2024, 3, 1, 12)


def _film(
    shots: int = 60,
    extras_a_day: int = 20,
    *,
    starred: tuple[int, ...] = (),
    videos: tuple[int, ...] = (),
    cards: dict[int, str] | None = None,
    seed: int = 1,
) -> SettledCut:
    """A shot a day of four seconds, with extra pictures taken in the hours after each."""
    days = [_FIRST_DAY + timedelta(days=n) for n in range(shots)]
    cut = tuple(
        CutShot(
            f"shot-{n}",
            4.0,
            moving=n in videos,
            favourite=n in starred,
            taken_at=day,
            card=(cards or {}).get(n),
        )
        for n, day in enumerate(days)
    )
    photos = tuple(
        FilmPhoto(f"shot-{n}", day, "", n, 4.0, n in starred, "portrait")
        for n, day in enumerate(days)
        if n not in videos and 0 < n < shots - 1
    )
    extras = tuple(
        ExtraPicture(
            f"extra-{n}-{m}",
            day + timedelta(minutes=30 * (m + 1)),
            "",
            n + 1,
            f"shot-{n}",
            "period",
            "",
            False,
            0.5,
            "portrait",
        )
        for n, day in enumerate(days)
        for m in range(extras_a_day)
    )
    material = GroupMaterial(photos, extras, ties=_outings(photos, extras))
    return SettledCut(cut, 6.5, seed=seed, beat_seconds=0.6, material=material)


def _outings(
    photos: tuple[FilmPhoto, ...], extras: tuple[ExtraPicture, ...]
) -> dict[str, tuple[str, ...]]:
    """Every photo is of an outing of its own, and so are the pictures beside it."""
    beside = {photo.asset_id: photo.asset_id for photo in photos}
    beside |= {extra.asset_id: extra.beside for extra in extras}
    return {key: (f"outing {shot}",) for key, shot in beside.items()}


def _with_extras(cut: SettledCut, extras: tuple[ExtraPicture, ...]) -> SettledCut:
    photos = cut.material.photos
    return replace(cut, material=GroupMaterial(photos, extras, ties=_outings(photos, extras)))


def _planned(cut: SettledCut, orientation: str = "portrait") -> tuple[Unit, ...]:
    step = DynamicStep(cut.seed, (ManyPictures(orientation),), cut.material)
    return step.plan(cut).units


def _start(cut: SettledCut, unit: Unit) -> float:
    names = [shot.asset_id for shot in cut.shots]
    return sum(shot.seconds for shot in cut.shots[: names.index(unit.chosen[0])])


def _starts(cut: SettledCut) -> list[float]:
    """When each group starts, in seconds of the finished film."""
    step = DynamicStep(cut.seed, (ManyPictures("portrait"),), cut.material)
    plan = step.plan(cut)
    film = fit_units(cut, plan.units, 0.6)
    starts, at = [], 0.0
    for row in film.sequence:
        if row.unit.kind == GROUP:
            starts.append(at)
        at += film.lengths.get(row.unit.pictures[0].asset_id, row.seconds)
    return starts


def test_a_film_gets_about_one_group_every_forty_seconds():
    apart = []
    for seed in range(12):
        starts = _starts(_film(seed=seed))
        assert 5 <= len(starts) <= 7
        assert starts[0] >= 6
        apart += [b - a for a, b in pairwise(starts)]
    assert 35 <= statistics.median(apart) <= 45
    assert sum(33 <= gap <= 48 for gap in apart) >= 0.9 * len(apart)


def test_every_proposal_fits_a_film_with_time_for_it():
    """What the maker says a group needs passes the plan's own checks, smaller ones included."""
    cut = _film(200)
    for unit in ManyPictures("portrait").units(cut):
        assert fit_units(cut, (), 0.6, proposed=[unit]).left_out == 0


@pytest.mark.parametrize("extras", [0, 1, 3])
def test_too_few_pictures_make_no_group(extras):
    assert _planned(_film(extras_a_day=extras)) == ()


def _tied(cut: SettledCut, ties: dict[str, tuple[str, ...]]) -> SettledCut:
    return replace(cut, material=replace(cut.material, ties=ties))


def test_pictures_of_the_same_days_with_nothing_in_common_make_no_group():
    """Around every photo there are twenty pictures, each of something else."""
    cut = _film()
    everything = (*cut.material.photos, *cut.material.extras)
    assert _planned(cut)
    assert _planned(_tied(cut, {row.asset_id: (row.asset_id,) for row in everything})) == ()
    assert _planned(_tied(cut, {})) == ()


@pytest.mark.parametrize("subject", ["outing 1", "person kit", "place L01"])
def test_an_outing_a_person_or_a_place_holds_a_group_together(subject):
    """Half the pictures around each photo show what it shows; only those are in its group."""
    cut = _film(extras_a_day=40)
    ours = {row.asset_id for row in cut.material.extras[::2]}
    ties = {row.asset_id: (subject,) for row in cut.material.photos}
    ties |= dict.fromkeys(ours, (subject,))
    units = _planned(_tied(cut, ties))
    assert units
    assert all(set(unit.extra) <= ours for unit in units)


def test_the_pictures_of_a_group_all_share_the_same_thing():
    """The photo is of an outing and of a person: a group shows the one or the other, no mix."""
    cut = _film(extras_a_day=40)
    ties = {row.asset_id: ("outing 1", "person kit") for row in cut.material.photos}
    for n, row in enumerate(cut.material.extras):
        ties[row.asset_id] = ("outing 1",) if n % 2 else ("person kit",)
    units = _planned(_tied(cut, ties))
    assert units
    assert all(len({ties[key] for key in unit.extra}) == 1 for unit in units)


def test_a_film_with_too_few_pictures_for_a_wall_gets_a_mosaic_and_never_two_in_a_row():
    for seed in range(4):
        units = _planned(_film(extras_a_day=10, seed=seed))
        assert [unit.effect for unit in units] == [MOSAIC]


@pytest.mark.parametrize("day", [7, 13])
def test_a_film_with_pictures_for_one_group_gets_it_wherever_they_are(day):
    """A minute of film: when its group is due is drawn before anyone looks where it can stand."""
    for seed in range(30):
        cut = _film(16, seed=seed)
        there = tuple(extra for extra in cut.material.extras if extra.beside == f"shot-{day}")
        groups = _planned(_with_extras(cut, there))
        assert [unit.chosen for unit in groups] == [(f"shot-{day}",)]


def test_a_place_whose_pictures_are_too_much_alike_leaves_the_group_to_another():
    """One photo has the most pictures, all of the same few seconds; the next one has enough."""
    for seed in range(30):
        cut = _film(16, seed=seed)
        alike = tuple(
            replace(extra, taken=cut.material.photos[4].taken + timedelta(hours=1, seconds=n))
            for n, extra in enumerate(e for e in cut.material.extras if e.beside == "shot-5")
        )
        others = tuple(e for e in cut.material.extras if e.beside == "shot-6")[:12]
        groups = _planned(_with_extras(cut, (*alike, *others)))
        assert [unit.chosen for unit in groups] == [("shot-6",)]


def test_a_short_film_goes_without():
    assert _planned(_film(3)) == ()


def test_a_wall_opens_on_its_photo_and_a_mosaic_ends_on_it():
    units = [unit for seed in range(4) for unit in _planned(_film(seed=seed))]
    assert {unit.effect for unit in units} == {WALL, MOSAIC}
    for unit in units:
        (photo,) = (row for row in unit.pictures if row.role == "chosen")
        wall = unit.effect == WALL
        assert photo.options[SHOWN] == (OPENS if wall else CLOSES)
        assert unit.leaves == (None if wall else 10)
        others = sorted({row.enters for row in unit.pictures if row is not photo})
        assert others == ([2, 3, 4, 5] if wall else [1, 2, 3])
        # As long as in the film these come from.
        assert 6.0 <= unit.beats * 0.6 <= 7.8


def test_never_two_of_a_kind_in_a_row_and_none_leans_like_the_last():
    for seed in range(20):
        units = _planned(_film(seed=seed))
        assert all(a.effect != b.effect for a, b in pairwise(units))
        tilts = [unit.options["tilt"] for unit in units if unit.effect == MOSAIC]
        assert all(a * b < 0 for a, b in pairwise(tilts))
        assert all(6 <= abs(tilt) <= 11 for tilt in tilts)
        for kind in (WALL, MOSAIC):
            ways = [unit.options["way"] for unit in units if unit.effect == kind]
            assert all(a == -b for a, b in pairwise(ways))


def test_every_group_fills_a_grid_and_has_spare_pictures():
    for seed in range(6):
        for unit in _planned(_film(extras_a_day=24, seed=seed)):
            spare = [row for row in unit.pictures if row.options.get(SPARE)]
            shown = len(unit.pictures) - len(spare)
            assert shown in ((12, 16, 20) if unit.effect == WALL else (9, 12))
            assert len(spare) == 4
            assert unit.pictures[-4:] == tuple(spare)
            dates = [row.taken_at for row in unit.pictures if row.role != "chosen"]
            assert dates[: shown - 1] == sorted(dates[: shown - 1])


def test_a_picture_that_changes_leaves_the_other_groups_as_they_were():
    for seed in range(6):
        cut = _film(seed=seed)
        before = _planned(cut)
        changed = before[len(before) // 2]
        gone = changed.extra[0]
        left = tuple(extra for extra in cut.material.extras if extra.asset_id != gone)
        after = _planned(replace(cut, material=replace(cut.material, extras=left)))

        def rest(units: tuple[Unit, ...], own: Unit = changed) -> list[Unit]:
            return [unit for unit in units if unit.chosen != own.chosen]

        assert rest(after) == rest(before)
        assert gone not in {key for unit in after for key in unit.extra}


def test_only_an_upright_photo_opens_a_wall():
    cut = _film()
    photos = tuple(
        replace(photo, shape="landscape" if photo.position % 2 else "portrait")
        for photo in cut.material.photos
    )
    cut = replace(cut, material=replace(cut.material, photos=photos))
    walls = [unit for unit in _planned(cut) if unit.effect == WALL]
    assert walls
    assert all(int(unit.chosen[0].split("-")[1]) % 2 == 0 for unit in walls)


@pytest.mark.parametrize("orientation", ["landscape", "square", None])
def test_only_an_upright_film_gets_groups_for_now(orientation):
    assert _planned(_film(), orientation) == ()


def test_the_whole_group_stands_at_least_two_and_a_half_seconds():
    for unit in _planned(_film()):
        arrived = max(row.enters for row in unit.pictures)
        until = unit.leaves if unit.leaves is not None else unit.needs[0].comfortable
        # Even at the shortest it may be made.
        assert (until - arrived) * 0.6 * unit.needs[0].least / unit.needs[0].comfortable >= 2.5


def test_starred_photos_keep_their_own_shot_when_another_can_take_the_group():
    # However near a starred one stands to the time a group is due, at the film's end too.
    for (shots, others), seed in product(((56, 3), (60, 4)), range(20)):
        starred = tuple(n for n in range(shots) if n % others != 1)
        units = _planned(_film(shots, starred=starred, seed=seed))
        assert units
        assert not any(row.starred for unit in units for row in unit.pictures)


def test_a_film_of_stars_marks_the_one_it_takes():
    units = _planned(_film(starred=tuple(range(60))))
    assert units
    assert all(row.starred for unit in units for row in unit.pictures if row.role == "chosen")


def test_videos_are_never_taken():
    cut = _film(videos=tuple(range(0, 60, 3)))
    videos = {f"shot-{n}" for n in range(0, 60, 3)}
    assert not videos & {key for unit in _planned(cut) for key in unit.chosen}


def test_no_group_spans_a_card():
    cards = {n: f"month_divider_{n}" for n in range(1, 60)}
    assert all(len(unit.chosen) == 1 for unit in _planned(_film(cards=cards)))


def test_pictures_of_nearly_the_same_second_never_stand_together():
    cut = _film()
    twins = tuple(
        replace(e, asset_id=f"{e.asset_id}-b", taken=e.taken + timedelta(seconds=5))
        for e in cut.material.extras
    )
    cut = _with_extras(cut, (*cut.material.extras, *twins))
    units = _planned(cut)
    assert units
    for unit in units:
        times = sorted(datetime.fromisoformat(r.taken_at) for r in unit.pictures if r.taken_at)
        assert all((b - a).total_seconds() >= 20 for a, b in pairwise(times))


def test_no_picture_is_shown_twice_in_a_film():
    shown = [row.asset_id for unit in _planned(_film(200)) for row in unit.pictures]
    assert len(shown) == len(set(shown))


def test_the_same_film_has_the_same_groups_and_another_seed_others():
    assert _planned(_film(seed=3)) == _planned(_film(seed=3))
    looks = {
        tuple((unit.effect, unit.chosen, len(unit.pictures)) for unit in _planned(_film(seed=s)))
        for s in range(6)
    }
    assert len(looks) == 6


def test_pictures_are_spread_over_the_day_and_not_taken_from_one_walk():
    """Twenty pictures of one half hour and one an hour apart: most come from different hours."""
    cut = _film(40, 0)
    day = _FIRST_DAY + timedelta(days=5)
    walk = [day + timedelta(minutes=10 + 1.5 * n) for n in range(20)]
    apart = [day + timedelta(hours=1 + n) for n in range(6)]
    extras = tuple(
        ExtraPicture(f"extra-{n}", at, "", 6, "shot-5", "period", "", False, 0.5, "portrait")
        for n, at in enumerate([*walk, *apart])
    )
    cut = _with_extras(cut, extras)
    units = [
        next(iter(ManyPictures("portrait").units(replace(cut, seed=n))), None) for n in range(9)
    ]
    for unit in filter(None, units):
        hours = [
            row.asset_id
            for row in [row for row in unit.pictures if row.role == "extra"]
            if int(row.asset_id[6:]) >= 20
        ]
        assert len(hours) >= min(4, len([row for row in unit.pictures if row.role == "extra"]) - 2)
    assert any(units)


def test_the_nearest_days_come_first():
    cut = _film(40, 0)
    near = [_FIRST_DAY + timedelta(days=5, hours=1 + n) for n in range(8)]
    far = [_FIRST_DAY + timedelta(days=6, hours=-1 - n) for n in range(8)]
    extras = tuple(
        ExtraPicture(f"extra-{n}", at, "", 6, "shot-5", "period", "", False, 0.5, "portrait")
        for n, at in enumerate(at for pair in zip(far, near, strict=True) for at in pair)
    )
    taken = [at.isoformat() for at in near]
    shots = [cut.shots[5].taken_at]
    picked = _picked(extras, shots, 6, random.Random(3))
    assert all(extra.taken.isoformat() in taken for extra in picked[:2])


def test_a_join_never_stands_beside_a_groups_photo():
    """Groups are planned first. A join is drawn from the pictures of both its shots, and a photo
    in a group has no plain start or end to draw from."""
    look = ShotLook(3 / 4, (), sharpness=200.0, brightness=120.0, lively=True)
    context = FilmContext(Path(), "year_in_review", (), orientation="portrait")
    for seed in range(20):
        cut = replace(_film(seed=seed), look=lambda _key: look)
        makers = (ManyPictures("portrait"), shared_joins(context))
        units = DynamicStep(seed, makers, cut.material).plan(cut).units
        grouped = {key for unit in units if unit.kind == GROUP for key in unit.chosen}
        joined = {key for unit in units if unit.kind == JOIN for key in unit.chosen}
        assert grouped and joined
        assert not grouped & joined
