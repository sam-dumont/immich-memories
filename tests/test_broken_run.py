"""A favourite clip that fell out of the cut can play between its photos."""

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import CHAIN
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.fit import fit_units
from immich_memories.analysis.dynamic.step import production_step
from immich_memories.analysis.dynamic.units import PASSAGE
from immich_memories.analysis.structure.group_material import ExtraVideo, GroupMaterial
from immich_memories.config.loader import Config
from immich_memories.generate_chain import at_tempo

_START = datetime(2031, 1, 1, 10)


def _shot(n, seconds=4.0, *, moving=False):
    return CutShot(str(n), seconds, moving=moving, taken_at=_START + timedelta(minutes=n))


_SIX = tuple(_shot(n) for n in range(6))
_CLIP = ExtraVideo("tap", _START + timedelta(minutes=2.5), 1.0, 3.0, 1.75, True, 3, "2", True)


def _plan(shots=_SIX, pieces=(_CLIP,), *, automatic=False, seed=3):
    film = FilmContext(Path("."), "day", (), automatic_length=automatic)
    step = production_step(Config(effects={"level": "light"}), film)
    assert step is not None
    step = replace(step, seed=seed, material=GroupMaterial(videos=pieces))
    return step.plan(SettledCut(shots, longest_photo=7))


def test_six_photos_keep_their_order_and_the_video_plays_at_its_capture_time():
    plan = _plan()
    [unit] = plan.units
    assert unit.kind == PASSAGE and unit.effect == CHAIN
    assert unit.beside == ("2", "3") and unit.extra == ("tap",)
    film = fit_units(SettledCut(_SIX, 7), plan.units, plan.beat_seconds, lengths=plan.lengths)
    assert [row.unit.key for row in film.sequence] == ["0", "1", "2", unit.key, "3", "4", "5"]
    assert film.sequence[3].seconds == pytest.approx(2)
    assert film.extra == pytest.approx(0, abs=0.001)
    assert at_tempo(unit, 0.45, plan.beat_seconds) == unit


@pytest.mark.parametrize(
    ("shots", "piece"),
    [
        (_SIX, replace(_CLIP, starred=False)),
        (_SIX[:4], _CLIP),
        (_SIX, replace(_CLIP, taken=_START + timedelta(hours=1))),
        ((*_SIX[:4], _shot(4, moving=True), _SIX[5]), _CLIP),
    ],
    ids=["ordinary", "four", "outside", "interrupted"],
)
def test_no_video_without_a_favourite_inside_five_consecutive_photos(shots, piece):
    assert not _plan(shots, (piece,)).units


def test_only_the_photos_of_this_run_can_pay_for_an_asked_length():
    short = tuple(_shot(n, 3.5) for n in range(6))
    shots = (_shot(-2, 7), _shot(-1, moving=True), *short)
    assert not _plan(shots).units
    [unit] = _plan(shots, automatic=True).units
    assert unit.extra == ("tap",)


def test_a_piece_by_the_last_photo_does_not_shorten_a_photo_past_a_video():
    shots = (*_SIX, _shot(6, moving=True), _shot(7, 7))
    piece = replace(_CLIP, taken=_START + timedelta(minutes=4.5), ends=3.25)
    plan = _plan(shots, (piece,))
    [unit] = plan.units
    assert unit.beside == ("4", "5")
    assert "6" not in plan.lengths and "7" not in plan.lengths
    holds = sum(plan.lengths.get(s.asset_id, s.seconds) for s in _SIX)
    assert holds == pytest.approx(24 - 2.25)


def test_a_long_piece_stops_at_two_and_a_half_seconds_even_without_a_sound_peak():
    piece = replace(_CLIP, ends=4.5, sound=False)
    plan = _plan(pieces=(piece,))
    [unit] = plan.units
    assert unit.beats * plan.beat_seconds == pytest.approx(2.5)


def test_one_per_run_and_at_least_a_minute_apart():
    shots = (*_SIX, _shot(6, moving=True), *(_shot(n) for n in range(7, 13)))
    later = replace(_CLIP, asset_id="later", taken=_START + timedelta(minutes=8.5))
    plan = _plan(shots, (_CLIP, later))
    assert len(plan.units) == 1
    longer = (*_SIX, _shot(6, 50, moving=True), *shots[7:])
    plan = _plan(longer, (_CLIP, later))
    assert [u.extra for u in plan.units] == [("tap",), ("later",)]
    assert "6" not in plan.lengths


def test_videos_sharing_the_screen_count_once_towards_the_minute():
    pair = tuple(replace(_shot(n, 21, moving=True), slot=("6", "7")) for n in (6, 7))
    shots = (*_SIX, *pair, *(_shot(n) for n in range(8, 14)))
    later = replace(_CLIP, asset_id="later", taken=_START + timedelta(minutes=9.5))
    assert len(_plan(shots, (_CLIP, later)).units) == 1


def test_two_favourites_in_one_run_give_a_repeatable_choice():
    other = replace(_CLIP, asset_id="other", taken=_START + timedelta(minutes=3.5))
    pieces = (_CLIP, other)
    [unit] = _plan(pieces=pieces).units
    assert _plan(pieces=pieces).units == (unit,)
    assert any(_plan(pieces=pieces, seed=n).units[0].extra != unit.extra for n in range(10))
