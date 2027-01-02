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
ANY = ShotLook(16 / 9, (FACE,), lively=True)


def _cut(look=ANY, count=60, seconds=4.0, **shot):
    looks = look if callable(look) else lambda _: look
    shots = tuple(
        CutShot(f"shot-{n}", seconds, overlap_after=0.0, taken_at=DAY + timedelta(days=n), **shot)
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


def test_one_cut_in_seven_is_a_join_and_the_kinds_take_turns():
    units = _units(_cut(count=56))

    assert {unit.kind for unit in units} == {JOIN}
    kinds = [unit.effect for unit in units]
    assert [place // 7 for place in _places(units)] == list(range(8))
    assert max(Counter(kinds).values()) - min(Counter(kinds).values()) <= 1
    assert set(kinds) == {WHIP, PUNCH, COLOUR, INSET}
    assert all(before != after for before, after in pairwise(kinds))


def test_a_film_that_cuts_slowly_has_its_joins_further_apart():
    assert _places(_units(_cut(seconds=7.0))) == _places(_units(_cut(seconds=2.5)))


@pytest.mark.parametrize("seed", range(4))
def test_a_long_film_has_as_many_joins_in_every_part_of_it(seed):
    units = _units(_cut(count=168), seed)

    assert set(Counter(place * 4 // 168 for place in _places(units)).values()) == {6}
    kinds = [unit.effect for unit in units]
    assert all(before != after for before, after in pairwise(kinds))


def test_the_kinds_that_fit_take_turns_when_there_are_only_two():
    calm = replace(ANY, lively=False)

    kinds = [unit.effect for unit in _units(_cut(count=56, look=calm))]

    assert set(kinds) == {COLOUR, INSET} and len(kinds) == 8
    assert all(before != after for before, after in pairwise(kinds))


def test_cuts_next_to_a_shared_screen_count_it_as_one():
    pairs = tuple(
        replace(shot, slot=(f"shot-{n - n % 2}", f"shot-{n - n % 2 + 1}")) if n < 28 else shot
        for n, shot in enumerate(_cut(count=56).shots)
    )

    # 14 shared screens and 28 shots on their own: 42 screens, and the first 14 have no join.
    assert len(_units(replace(_cut(count=56), shots=pairs))) == 4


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
    assert _units(replace(_cut(), smart_fade=0.5)) == ()


# --- which ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("look", "shot", "kinds"),
    [
        (ANY, {}, {WHIP, PUNCH, COLOUR, INSET}),
        (replace(ANY, lively=False), {}, {COLOUR, INSET}),
        (ANY, {"moving": True}, {WHIP, PUNCH}),
        (replace(ANY, faces=None), {}, {WHIP, PUNCH, COLOUR}),
        (replace(ANY, faces=EVERYWHERE), {}, {WHIP, PUNCH, COLOUR}),
        (replace(ANY, faces=((0.05, 0.0, 0.95, 1.0),)), {}, {WHIP, PUNCH}),
        (replace(ANY, lively=False), {"moving": True}, set()),
        (None, {}, set()),
    ],
    ids=[
        "everything fits", "nothing goes on", "videos", "faces unknown", "faces everywhere", "a face that fills it", "videos nothing goes on in", "no preview",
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
    return {key: unit.options[key] for key in ("seed", "side", "lean") if key in unit.options}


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
    leans = [unit.options["lean"] for unit in units if unit.effect == INSET]
    assert all(abs(lean) <= 1 for lean in leans)
    assert all(abs(abs(one) - abs(other)) > 0.05 for one, other in pairwise(leans))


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


@pytest.mark.parametrize("blank_at", [1, 2], ids=["outgoing", "incoming"])
def test_a_blank_shot_gets_a_plain_cut_but_a_dark_picture_with_detail_can_have_a_join(blank_at):
    # The only possible join is between shots 1 and 2. Both previews average the same grey.
    flat = np.full((180, 320), 20, np.uint8)
    stripes = flat.copy()
    stripes[:, :160], stripes[:, 160:] = 0, 40
    dark = look_of(_jpeg(stripes), (), ())
    blank = look_of(_jpeg(flat), (), ())

    assert _units(_cut(dark, count=3))
    assert not _units(_cut(lambda n: blank if n == blank_at else dark, count=3))


def test_a_join_needs_more_than_sensor_noise_in_the_dark():
    night = np.random.default_rng(42).integers(0, 16, (180, 320), np.uint8)
    noise = look_of(_jpeg(night), (), ())
    night[60:100, 120:180] = 170
    lit = look_of(_jpeg(night), (), ())

    assert _units(_cut(lit, count=3))
    assert not _units(_cut(lambda n: noise if n == 2 else lit, count=3))


def test_a_picture_is_read_for_its_shape_its_faces_and_what_goes_on():
    noise = np.random.default_rng(1).integers(90, 200, (300, 600, 1), np.uint8).repeat(3, axis=2)
    dark = np.full((600, 300, 3), 20, np.uint8)

    busy = look_of(_jpeg(noise), (FACE,), (("frame_kind", "two-people"), ("activity", "playing")))
    still = look_of(_jpeg(dark), None, (("activity", "eating-drinking"),))

    assert (busy.aspect, busy.faces) == (2.0, (FACE,))
    assert busy.lively
    assert (still.aspect, still.faces) == (0.5, None)
    assert not still.lively
    assert look_of(b"not a picture", (), ()) is None
