"""A map takes over from the shot before it and gives way to the one after it, so those two keep
their own screen, their own length and a straight cut on their other side."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.looks import ShotLook
from immich_memories.analysis.dynamic.many_pictures import ManyPictures
from immich_memories.analysis.dynamic.shared_joins import shared_joins
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import GROUP, JOIN, PASSAGE, Need, Unit
from immich_memories.analysis.structure.group_material import (
    ExtraPicture,
    FilmPhoto,
    GroupMaterial,
)
from immich_memories.route_map.names import ROUTE_TILTED

_SHOTS = 45
_MAPS_BEFORE = (0, 9, 18, 27, 36)
# A picture every join may go into and out of.
_ANY = ShotLook(16 / 9, ((0.42, 0.2, 0.58, 0.42),), sharpness=200.0, brightness=120.0, lively=True)


class _Maps:
    """A map before each of these shots, the first of them after the title."""

    switch = None
    extra_pictures = None

    def units(self, cut: SettledCut):
        for number, place in enumerate(_MAPS_BEFORE):
            before = cut.shots[place - 1].asset_id if place else None
            yield Unit(
                PASSAGE,
                (),
                ROUTE_TILTED,
                needs=(Need(0, 9.0, 11.0),),
                beside=(before, cut.shots[place].asset_id),
                options={"number": number},
            )


def _outing() -> SettledCut:
    """One busy day: a shot every eight minutes, four more pictures around each."""
    at = [datetime(2030, 4, 1, 8) + timedelta(minutes=8 * n) for n in range(_SHOTS)]
    photos = tuple(
        FilmPhoto(f"s{n}", at[n], "", n, 4.0, False, "portrait") for n in range(1, _SHOTS - 1)
    )
    extras = tuple(
        ExtraPicture(
            f"e{n}-{more}", at[n] + timedelta(seconds=40 * (more + 1)), "", n + 1, f"s{n}",
            "period", "", False, 0.5, "portrait",
        )
        for n in range(_SHOTS)
        for more in range(4)
    )  # fmt: skip
    # One ride: every picture of it may stand with any other.
    ties = {row.asset_id: ("the ride",) for row in (*photos, *extras)}
    return SettledCut(
        tuple(CutShot(f"s{n}", 4.0, overlap_after=0.0, taken_at=at[n]) for n in range(_SHOTS)),
        6.5,
        beat_seconds=0.6,
        material=GroupMaterial(photos, extras, one_event=True, ties=ties),
        allowed_seconds=4 * _SHOTS + 35,
        map_seconds=35,
        look=lambda _asset_id: _ANY,
    )


@pytest.fixture(scope="module", params=range(6))
def planned(request):
    cut = _outing()
    film = FilmContext(Path(), "special_day", (), orientation="portrait")
    rest = (ManyPictures("portrait"), shared_joins(film))
    units = DynamicStep(request.param, (_Maps(), *rest), cut.material).plan(cut).units
    beside = {key for unit in units for key in unit.beside if key is not None}
    alone = DynamicStep(request.param, rest, cut.material).plan(cut).units
    return units, beside, sum(unit.kind == GROUP for unit in alone)


def test_the_maps_the_groups_and_the_joins_all_have_their_place(planned):
    units, beside, _ = planned

    assert sum(unit.kind == PASSAGE for unit in units) == len(_MAPS_BEFORE)
    assert len(beside) == 2 * len(_MAPS_BEFORE) - 1
    assert sum(unit.kind == GROUP for unit in units) >= 2
    assert any(unit.kind == JOIN for unit in units)


@pytest.mark.parametrize("kind", [GROUP, JOIN])
def test_no_group_and_no_drawn_join_takes_a_shot_beside_a_map(planned, kind):
    units, beside, _ = planned

    assert not [unit.key for unit in units if unit.kind == kind and {*unit.chosen} & beside]


def test_maps_do_not_cost_the_film_its_groups(planned):
    units, _, without_maps = planned

    assert without_maps >= 3
    assert abs(sum(unit.kind == GROUP for unit in units) - without_maps) <= 1
