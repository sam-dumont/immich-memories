"""Groups in the film of one busy day: two of them, of different kinds, from what the day has left."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.group_times import CLOSES, OPENS, SHOWN
from immich_memories.analysis.dynamic.many_pictures import SPARE, ManyPictures
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.analysis.structure.group_material import (
    ExtraPicture,
    FilmPhoto,
    GroupMaterial,
)
from immich_memories.generate_dynamic import UnitToDraw
from immich_memories.generate_groups import _with_a_place
from immich_memories.processing.group_grids import MOSAIC, WALL
from tests.editorial_film_fixtures import Day
from tests.test_extra_pictures import GROUP_MATERIAL, MAY, film, film_source, library

_ALIKE = 3


@pytest.fixture(params=[80, 100])
def cut(request, tmp_path: Path, monkeypatch) -> SettledCut:
    """A film of one day with 170 photos, three in a row of each view, as selection and the
    extra-pictures step leave it. Every film photo and extra picture is upright."""

    def one_day(path, _days, **kept):
        day = [Day(date(2030, 5, 4), "Race day", moments=10)]
        gaps = {"picture_gap": timedelta(minutes=2), "moment_gap": timedelta(minutes=54)}
        event = {"span": MAY, "pictures": 17, "product": "special_day"}
        return film_source(path, day, **kept | event | gaps)

    monkeypatch.setattr("tests.test_extra_pictures.film_source", one_day)
    source = library(tmp_path, seconds=request.param)
    order = sorted(source.assets, key=lambda key: source.assets[key].local_taken_at)
    view = {key: number // _ALIKE for number, key in enumerate(order)}

    def scene(asset_id: str) -> np.ndarray:
        return np.eye(len(order))[view[asset_id]]

    made = film(source, scene_print=scene)
    material = GroupMaterial.from_record(made.plan[GROUP_MATERIAL])
    shots = []
    for row in made.plan["carriers"]:
        asset = source.assets[row["asset_id"]]
        taken = asset.local_taken_at.replace(tzinfo=None)
        shots.append(CutShot(asset.id, row["seconds"], favourite=asset.is_favorite, taken_at=taken))
    assert len(source.assets) == 170
    # Many are alike, and enough are left: never a view the film or another one shows at that time.
    shown = [(view[row.asset_id], row.taken) for row in material.extras]
    assert 25 <= len(shown) <= 45
    in_film = [
        (view[key], source.assets[key].local_taken_at) for key in (s.asset_id for s in shots)
    ]
    for n, (what, taken) in enumerate(shown):
        for other, at in (*shown[:n], *in_film):
            assert what != other or abs(taken - at) > timedelta(minutes=10)
    upright = GroupMaterial(
        tuple(replace(photo, shape="portrait") for photo in material.photos),
        tuple(replace(extra, shape="portrait") for extra in material.extras),
        one_event=material.one_event,
        ties=material.ties,
    )
    assert material.one_event
    return SettledCut(tuple(shots), 6.5, beat_seconds=0.6, material=upright)


def _of_their_day(material: GroupMaterial) -> GroupMaterial:
    """The same, with every picture tied to those of its day, as those of one event are."""
    everything = (*material.photos, *material.extras)
    return replace(material, ties={row.asset_id: (str(row.taken.date()),) for row in everything})


def _groups(cut: SettledCut, seed: int) -> Sequence[Unit]:
    material = cut.material if cut.material.ties else _of_their_day(cut.material)
    return DynamicStep(seed, (ManyPictures("portrait"),), material).plan(cut).units


def test_the_film_of_a_busy_day_gets_two_different_groups_one_of_them_a_grid(cut):
    for seed in range(20):
        units = _groups(cut, seed)
        assert len({unit.effect for unit in units}) == 2 == len(units)
        assert any(unit.effect in {WALL, MOSAIC} for unit in units)
        plan = fit_units(cut, units, 0.6)
        assert plan.left_out == 0
        assert plan.extra <= plan.most_extra


def test_a_group_takes_in_no_starred_photo_and_shows_the_film_s_in_order(cut):
    starred = {shot.asset_id for shot in cut.shots if shot.favourite}
    order = [shot.asset_id for shot in cut.shots]
    taken_in = 0
    for seed in range(20):
        for unit in _groups(cut, seed):
            main = next(row.asset_id for row in unit.pictures if SHOWN in row.options)
            shows = next(row.options[SHOWN] for row in unit.pictures if SHOWN in row.options)
            assert not starred & (set(unit.chosen) - {main})
            assert len(unit.chosen) <= 4
            first = order.index(unit.chosen[0])
            assert list(unit.chosen) == order[first : first + len(unit.chosen)]
            # What comes next in the film is what comes next in time.
            assert shows != OPENS or main == unit.chosen[0]
            assert shows != CLOSES or main == unit.chosen[-1]
            taken_in += len(unit.chosen) > 1
    assert taken_in


def test_a_group_mixes_the_moments_of_the_day(cut):
    moment = {extra.asset_id: extra.moment for extra in cut.material.extras}
    for seed in range(20):
        for unit in _groups(cut, seed):
            shown = [row.asset_id for row in unit.pictures if row.role == "extra"]
            if len(shown) >= 6:
                assert len({moment[key] for key in shown}) >= 2


def test_a_photo_of_the_film_never_loses_its_place_to_a_lost_extra_picture(cut):
    unit = next(
        unit
        for seed in range(20)
        for unit in _groups(cut, seed)
        if len(unit.chosen) > 1 and unit.effect in {WALL, MOSAIC}
    )
    lost = [row for row in unit.pictures if row.role == "extra" and not row.options.get(SPARE)][:2]
    left = tuple(row for row in unit.pictures if row not in lost and not row.options.get(SPARE))
    asked = UnitToDraw(
        replace(unit, pictures=left), 8.0, tuple(row.enters for row in left), unit.leaves
    )

    kept = _with_a_place(asked, unit.effect).unit

    assert len(kept.pictures) < len(left)
    assert set(unit.chosen) <= {row.asset_id for row in kept.pictures}


@pytest.mark.parametrize("lost", [0, 1])
def test_a_spare_picture_is_only_shown_for_a_lost_one(cut, lost):
    kinds = set()
    for seed in range(20):
        for unit in _groups(cut, seed):
            planned = [row for row in unit.pictures if not row.options.get(SPARE)]
            if len(unit.pictures) - len(planned) < lost:
                continue
            gone = [row for row in planned if row.role == "extra"][:lost]
            left = tuple(row for row in unit.pictures if row not in gone)
            asked = UnitToDraw(
                replace(unit, pictures=left), 8.0, tuple(row.enters for row in left), unit.leaves
            )

            shown = _with_a_place(asked, unit.effect).unit.pictures

            assert len(shown) == len(planned)
            assert sum(bool(row.options.get(SPARE)) for row in shown) == lost
            kinds.add(unit.effect)
    assert len(kinds) >= 4


def test_a_film_of_many_days_takes_one_photo_a_group(cut):
    """There, every photo stands for a day of its own."""
    first = cut.shots[0].taken_at
    shots = tuple(
        replace(shot, taken_at=first + timedelta(days=9 * n)) for n, shot in enumerate(cut.shots)
    )
    extras = tuple(
        replace(
            extra, taken=first + timedelta(days=9 * (n // 9), hours=n % 9 + 1), after=n // 9 + 1
        )
        for n, extra in enumerate(cut.material.extras)
    )
    material = replace(cut.material, extras=extras, one_event=False)
    many = replace(cut, shots=shots, material=material)
    units = [unit for seed in range(20) for unit in _groups(many, seed)]
    assert units
    assert all(len(unit.chosen) == 1 for unit in units)


def _spread_out(seconds: float, extras: int = 27, *, days: int = 1, upright: int = 1) -> SettledCut:
    """A film of ten hours a day whose extra pictures lie one by one between its shots, never
    enough for a group between two of them. Every third shot is a video, every fifth photo is
    starred, and one picture in so many is upright."""
    count = round(seconds / 3.5)
    opens, lasts = datetime(2030, 5, 4, 8), timedelta(hours=10) * days
    taken = [opens + lasts * n / count for n in range(count)]
    shapes = ["portrait" if n % upright == 0 else "landscape" for n in range(count + extras)]
    shots = tuple(
        CutShot(f"shot-{n}", 3.5, moving=n % 3 == 1, favourite=n % 5 == 0, taken_at=at)
        for n, at in enumerate(taken)
    )
    photos = tuple(
        FilmPhoto(shot.asset_id, taken[n], f"m{n}", n, 3.5, shot.favourite, shapes[n])
        for n, shot in enumerate(shots)
        if not shot.moving
    )
    between = [opens + lasts * (n + 0.4) / extras for n in range(extras)]
    offered = tuple(
        ExtraPicture(
            f"extra-{n}", at, f"m{after}", after, shots[after - 1].asset_id, "moment", "", False,
            0.5, shapes[count + n],
        )
        for n, at in enumerate(between)
        for after in [sum(other < at for other in taken)]
    )  # fmt: skip
    return SettledCut(
        shots, 6.5, beat_seconds=0.6, material=GroupMaterial(photos, offered, one_event=days == 1)
    )


@pytest.mark.parametrize("seconds", [100, 157])
def test_a_day_with_few_pictures_between_its_shots_gets_two_groups_one_of_them_a_grid(seconds):
    cut = _spread_out(seconds)
    for seed in range(30):
        units = _groups(cut, seed)
        assert len({unit.effect for unit in units}) == 2 == len(units), seed
        assert any(unit.effect in {WALL, MOSAIC} for unit in units), seed
        assert fit_units(cut, units, 0.6).left_out == 0


@pytest.mark.parametrize("seconds", [100, 157])
def test_a_group_of_one_event_looks_back_to_the_group_before_it_and_never_ahead(seconds):
    cut = _spread_out(seconds)
    order = [shot.asset_id for shot in cut.shots]
    after = {extra.asset_id: extra.after for extra in cut.material.extras}
    looked_back = 0
    for seed in range(30):
        shown: list[str] = []
        ended = -1
        for unit in _groups(cut, seed):
            first, last = (order.index(unit.chosen[n]) for n in (0, -1))
            for key in unit.extra:
                assert ended < after[key] <= last + 1
                looked_back += after[key] < first
            # The others come in by their date, whatever stretch they are from.
            dates = [
                row.taken_at
                for row in unit.pictures
                if row.role == "extra" and not row.options.get(SPARE)
            ]
            assert dates == sorted(dates)
            shown += [row.asset_id for row in unit.pictures]
            ended = last
        assert len(shown) == len(set(shown))
    assert looked_back


def test_a_group_of_one_event_never_looks_back_past_a_card():
    cut = _spread_out(157)
    shots = tuple(
        replace(shot, card="place-2" if n == 25 else None) for n, shot in enumerate(cut.shots)
    )
    cut = replace(cut, shots=shots)
    after = {extra.asset_id: extra.after for extra in cut.material.extras}
    order = [shot.asset_id for shot in cut.shots]
    beyond = 0
    for seed in range(30):
        for unit in _groups(cut, seed):
            if order.index(unit.chosen[0]) >= 25:
                beyond += 1
                assert all(after[key] > 25 for key in unit.extra)
    assert beyond


def test_a_render_that_has_only_the_cut_takes_the_groups_of_one_event_as_planned():
    """The render settles the plan again, over the shots alone."""
    cut = _spread_out(157)
    bare = replace(cut, material=GroupMaterial())
    for seed in range(20):
        units = _groups(cut, seed)
        assert fit_units(bare, units, 0.6).effects == fit_units(cut, units, 0.6).effects
        assert len(fit_units(bare, units, 0.6).effects) == 2


def test_a_short_film_of_one_event_has_two_groups_where_they_fit_and_one_where_not():
    """Seventy seconds have room for two, fifty seldom."""
    for seconds, two in ((52, 5), (70, 30)):
        cut = _spread_out(seconds, 25)
        planned = [_groups(cut, seed) for seed in range(30)]
        assert sum(len(units) == 2 for units in planned) >= two
        assert all(any(unit.effect in {WALL, MOSAIC} for unit in units) for units in planned)
        assert all(fit_units(cut, units, 0.6).left_out == 0 for units in planned)

    other = replace(
        _spread_out(52, 25), material=replace(_spread_out(52, 25).material, one_event=False)
    )
    for short in (other, _spread_out(45)):
        assert max(len(_groups(short, seed)) for seed in range(20)) <= 1


@pytest.mark.parametrize("days", [1, 20])
def test_the_groups_of_any_other_film_stay_between_their_neighbours(days):
    """A day of a trip or of a year is as long as an event, and none."""
    cut = _spread_out(157, 200, days=days)
    cut = replace(cut, material=replace(cut.material, one_event=False))
    order = [shot.asset_id for shot in cut.shots]
    after = {extra.asset_id: extra.after for extra in cut.material.extras}
    units = [unit for seed in range(20) for unit in _groups(cut, seed)]
    assert units
    for unit in units:
        first, last = (order.index(unit.chosen[n]) for n in (0, -1))
        assert all(first <= after[key] <= last + 1 for key in unit.extra)


def test_a_day_with_five_extra_pictures_gets_small_groups_or_none():
    cut = _spread_out(81, 5)
    for seed in range(30):
        units = _groups(cut, seed)
        assert fit_units(cut, units, 0.6).left_out == 0
        shown = [row.asset_id for unit in units for row in unit.pictures]
        assert len(shown) == len(set(shown))
        # The film's own photos fill what the extra ones leave empty, four of them at most.
        assert all(len(unit.chosen) <= 4 and len(unit.pictures) <= 9 for unit in units)


def test_the_same_stage_all_evening_makes_no_wall():
    """Two dozen pictures, one view: a small group, or none."""
    cut = _spread_out(81, 24)
    one_view = GroupMaterial(
        tuple(replace(row, view="stage") for row in cut.material.photos),
        tuple(replace(row, view="stage") for row in cut.material.extras),
        one_event=True,
    )
    for seed in range(20):
        for unit in _groups(replace(cut, material=one_view), seed):
            assert unit.effect not in {WALL, MOSAIC}
            shown = [row for row in unit.pictures if not row.options.get(SPARE)]
            assert sum(row.role == "extra" for row in shown) <= 3


def test_photos_taken_in_bunches_still_make_two_groups():
    """As at a race: people stop, take three pictures in seconds, and ride on for an hour. Most of
    the film's photos are starred, so few of them move in."""
    cut = _spread_out(100, 36)
    first = cut.shots[0].taken_at
    bunched = tuple(
        replace(extra, taken=first + timedelta(hours=1.03 * (n // 3), seconds=40 + 9 * (n % 3)))
        for n, extra in enumerate(cut.material.extras)
    )
    shots = tuple(
        replace(shot, moving=False, favourite=n % 4 != 2) for n, shot in enumerate(cut.shots)
    )
    photos = tuple(
        FilmPhoto(shot.asset_id, shot.taken_at, "", n, 3.5, shot.favourite, "portrait")
        for n, shot in enumerate(shots)
    )
    placed = tuple(
        replace(extra, after=sum(shot.taken_at < extra.taken for shot in shots))
        for extra in bunched
    )
    cut = replace(cut, shots=shots, material=GroupMaterial(photos, placed, one_event=True))
    for seed in range(20):
        units = _groups(cut, seed)
        assert len({unit.effect for unit in units}) == 2 == len(units), seed
        assert any(unit.effect in {WALL, MOSAIC} for unit in units), seed
