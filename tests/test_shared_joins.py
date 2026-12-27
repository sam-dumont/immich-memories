"""Most shots cut plainly. Now and then one of the film's own joins stands on the cut."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
import pytest

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.looks import ShotLook, look_of
from immich_memories.analysis.dynamic.shared_joins import shared_joins
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import JOIN
from immich_memories.processing.drawn_joins import COLOUR, INSET, PUNCH, WHIP

DAY = datetime(2030, 6, 1, 12)
FACE = (0.42, 0.2, 0.58, 0.42)
EVERYWHERE = tuple((x, y, x + 0.2, y + 0.2) for x in (0.05, 0.75) for y in (0.05, 0.75))
# A picture every join may go into and out of.
ANY = ShotLook(16 / 9, (FACE,), sharpness=200.0, brightness=120.0, lively=True)
DULL = ShotLook(16 / 9, None, sharpness=10.0, brightness=40.0)


def _cut(look=ANY, count=60, **shot):
    looks = look if callable(look) else lambda _: look
    shots = tuple(
        CutShot(f"shot-{n}", 4.0, overlap_after=0.0, taken_at=DAY + timedelta(days=n), **shot)
        for n in range(count)
    )
    return SettledCut(shots, 7.5, look=lambda key: looks(int(key.split("-")[1])))


def _units(cut, seed=3, orientation="landscape"):
    film = FilmContext(Path(), "year_in_review", (), orientation=orientation)
    return DynamicStep(seed, (shared_joins(film),)).plan(cut).units


def _places(units):
    return [int(unit.key.split("-")[1]) for unit in units]


def _kinds_of(look, **shot):
    return {unit.effect for seed in range(6) for unit in _units(_cut(look, **shot), seed)}


# --- where ---------------------------------------------------------------------------------


def test_joins_are_rare_spread_and_none_of_the_last_three_kinds():
    units = _units(_cut(count=54))

    assert {unit.kind for unit in units} == {JOIN}
    kinds = [unit.effect for unit in units]
    assert set(kinds) == {WHIP, PUNCH, COLOUR, INSET}
    assert max(Counter(kinds).values()) <= 3
    assert all(len(set(kinds[n : n + 4])) == 4 for n in range(len(kinds) - 3))
    starts = [place * 4.0 for place in _places(units)]
    # Looked for every 18 s, and never more than 0.4 of that away from there.
    assert all(other - one >= 0.6 * 18 for one, other in pairwise(starts))
    assert (starts[-1] - starts[0]) / (len(starts) - 1) > 14


@pytest.mark.parametrize("seed", range(4))
def test_a_long_film_has_its_joins_in_every_part_of_it(seed):
    units = _units(_cut(count=160), seed)

    quarters = Counter(place * 4 // 160 for place in _places(units))
    assert set(quarters) == {0, 1, 2, 3}
    # As many in each part of it as a film of that part's length would have.
    assert min(quarters.values()) >= 4 and max(quarters.values()) - min(quarters.values()) <= 3
    kinds = [unit.effect for unit in units]
    assert all(before != after for before, after in pairwise(kinds))


def test_a_long_film_that_fits_only_two_kinds_is_not_filled_with_them():
    calm = replace(ANY, lively=False)

    kinds = Counter(unit.effect for unit in _units(_cut(count=160, look=calm)))

    assert set(kinds) == {COLOUR, INSET} and min(kinds.values()) >= 4 and max(kinds.values()) <= 7


def test_no_shot_has_a_join_on_both_sides_and_the_first_one_has_none():
    places = _places(_units(_cut(count=120)))

    assert 0 not in places
    assert all(other - one > 1 for one, other in pairwise(sorted(places)))


@pytest.mark.parametrize(
    "shot",
    [{"card": "month_divider_06"}, {"slot": ("shot-0", "shot-1")}, {"overlap_after": 0.5}],
    ids=["a card between", "a shared screen", "a fade"],
)
def test_no_join_where_there_is_no_straight_cut_between_two_shots(shot):
    cut = _cut()

    assert _units(replace(cut, shots=tuple(replace(s, **shot) for s in cut.shots))) == ()


def test_a_film_whose_joins_were_chosen_as_smart_gets_none_drawn():
    assert _units(replace(_cut(), smart_joins=True)) == ()


# --- which ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("look", "shot", "kinds"),
    [
        (ANY, {}, {WHIP, PUNCH, COLOUR, INSET}),
        (replace(ANY, lively=False), {}, {COLOUR, INSET}),
        (replace(ANY, brightness=60.0), {}, {COLOUR, INSET}),
        (replace(ANY, sharpness=30.0), {}, {WHIP, PUNCH}),
        (ANY, {"moving": True}, {WHIP, PUNCH}),
        (replace(ANY, faces=None), {}, {WHIP, PUNCH, COLOUR}),
        (replace(ANY, faces=EVERYWHERE), {}, {WHIP, PUNCH, COLOUR}),
        (replace(ANY, faces=((0.05, 0.0, 0.95, 1.0),)), {}, {WHIP, PUNCH}),
        (DULL, {}, set()),
        (None, {}, set()),
    ],
    ids=[
        "everything fits", "nothing goes on", "too dark for a fast move", "too soft to open",
        "videos", "faces unknown", "faces everywhere", "a face that fills it", "nothing fits", "no preview",
    ],
)  # fmt: skip
def test_a_join_only_stands_between_shots_that_fit_it(look, shot, kinds):
    assert _kinds_of(look, **shot) == kinds


def test_the_small_picture_comes_in_over_a_photo_only():
    looks = _cut()
    videos_first = tuple(replace(s, moving=n % 2 == 0) for n, s in enumerate(looks.shots))

    units = [u for seed in range(8) for u in _units(replace(looks, shots=videos_first), seed)]

    assert INSET not in {unit.effect for unit in units}
    opened = [int(u.key.split("-")[1]) + 1 for u in units if u.effect == COLOUR]
    assert opened and all(place % 2 for place in opened)


# --- how -----------------------------------------------------------------------------------


def test_the_same_film_gets_the_same_joins_and_another_one_its_own():
    cut = _cut()

    assert _units(cut) == _units(cut)
    looks = {tuple(str(unit.options) for unit in _units(cut, seed)) for seed in range(6)}
    assert len(looks) == 6


def _look(unit):
    return {key: unit.options[key] for key in ("seed", "side", "tilt") if key in unit.options}


def test_another_picture_in_the_film_leaves_the_other_joins_as_they_were():
    cut = _cut()
    before = _units(cut)
    changed = _places(before)[2]
    other = replace(ANY, aspect=9 / 16, faces=((0.1, 0.1, 0.3, 0.3),))

    after = _units(_cut(lambda n: other if n == changed else ANY))

    assert [_look(unit) for unit in after] == [_look(unit) for unit in before]
    kept = [n for n in range(len(before)) if n != 2]
    assert [after[n] for n in kept] == [before[n] for n in kept]


def test_two_of_a_kind_never_go_the_same_way_and_no_two_lean_alike():
    units = _units(_cut(count=120))

    for kind in (WHIP, PUNCH, COLOUR, INSET):
        sides = [unit.options["side"] for unit in units if unit.effect == kind]
        assert len(sides) > 1
        assert all(one == -other for one, other in pairwise(sides))
    leans = [unit.options["tilt"] for unit in units if unit.effect == INSET]
    assert all(2.5 <= abs(lean) <= 5.5 for lean in leans)
    assert all(abs(abs(one) - abs(other)) > 0.4 for one, other in pairwise(leans))


def test_no_two_dives_go_into_the_same_spot_and_no_two_swings_slant_alike():
    units = _units(_cut(count=120))

    dives = [unit.options for unit in units if unit.effect == PUNCH]
    swings = [unit.options for unit in units if unit.effect == WHIP]
    assert len({(*look["centre"], look["turn"]) for look in dives}) == len(dives) > 1
    assert len({look["slant"] for look in swings}) == len(swings) > 1
    assert all(1.5 <= abs(look["turn"]) <= 3.5 for look in dives)
    assert all(3 <= abs(look["slant"]) <= 7 for look in swings)


# --- reading a picture ---------------------------------------------------------------------


def _jpeg(picture):
    return cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()


def test_a_picture_is_read_for_its_light_its_detail_and_what_goes_on():
    noise = np.random.default_rng(1).integers(90, 200, (300, 600, 1), np.uint8).repeat(3, axis=2)
    dark = np.full((600, 300, 3), 20, np.uint8)

    busy = look_of(_jpeg(noise), (FACE,), (("frame_kind", "two-people"), ("activity", "playing")))
    still = look_of(_jpeg(dark), None, (("activity", "eating-drinking"),))

    assert (busy.aspect, busy.faces) == (2.0, (FACE,))
    assert busy.lit and busy.sharp and busy.lively
    assert (still.aspect, still.faces) == (0.5, None)
    assert not (still.lit or still.sharp or still.lively)
    assert look_of(b"not a picture", (), ()) is None
