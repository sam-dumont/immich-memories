"""What the finders found, put on the film's cuts: rarely, and only where both shots allow it."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.dynamic import found_joins as module
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.finds import time_passed
from immich_memories.analysis.dynamic.found_joins import (
    behind_what_crosses,
    carried_on,
    found_joins,
    through_an_opening,
)
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.processing.drawn_joins import (
    CARRY_ON,
    CROSSING,
    OPENING,
    DrawnJoin,
    played_join,
)
from immich_memories.processing.join_canvas import Canvas
from immich_memories.processing.join_carry_on import packed_outline
from immich_memories.processing.join_views import FittedPicture, ShotView

BOX = [(0.3, 0.2), (0.7, 0.2), (0.7, 0.8), (0.3, 0.8)]
POLE = [(-20, (1.1, 1.0), (1.2, 1.1)), (20, (-0.1, -0.2), (0.0, -0.1))]
FILM = FilmContext(Path(), "year_in_review", ())
DAY = datetime(2030, 6, 1, 12)


def _cut(count=40, **shot):
    shots = tuple(
        CutShot(f"shot-{n}", 4.0, overlap_after=0.0, taken_at=DAY + timedelta(days=n), **shot)
        for n in range(count)
    )
    return SettledCut(shots, 7.5, look=lambda _key: None)


def _between(first, make=through_an_opening, *marks, **more):
    marks = marks or ((BOX,) if make is through_an_opening else (POLE,))
    return make(f"shot-{first}", f"shot-{first + 1}", *marks, **more)


def _units(monkeypatch, found, cut=None, seed=3):
    monkeypatch.setattr(module, "_FINDERS", (lambda _film: lambda _cut: found,))
    return DynamicStep(seed, (found_joins(FILM),)).plan(cut or _cut()).units


def test_a_version_without_a_finder_has_nothing_to_make(monkeypatch):
    monkeypatch.setattr(module, "_FINDERS", (lambda _film: None,))

    assert found_joins(FILM) is None


def test_what_every_finder_says_can_be_drawn(monkeypatch):
    level = ((0.5, 0.5), (0.4, 0.42))
    found = [
        _between(1, through_an_opening, BOX, level),
        _between(29, behind_what_crosses),
    ]
    cut = _cut()
    shots = [replace(shot, moving=n == 29) for n, shot in enumerate(cut.shots)]

    units = _units(monkeypatch, found, replace(cut, shots=tuple(shots)))

    assert [unit.effect for unit in units] == [OPENING, CROSSING]
    assert {unit.switch for unit in units} == {"combinations"}
    places = (ShotView(FittedPicture(1.0, 1.0), 0.0),) * 2
    for unit in units:
        options = {**unit.options, "places": places}
        assert played_join(DrawnJoin(unit.effect, "x", options), Canvas(320, 180, 30.0))


def test_a_film_gets_one_of_a_kind_the_best_and_none_close_to_another(monkeypatch):
    found = [
        _between(4),
        _between(20, worth=2.0),
        _between(22, behind_what_crosses, worth=1.0),
        _between(30, behind_what_crosses),
    ]
    cut = _cut()
    shots = [replace(shot, moving=n in (22, 30)) for n, shot in enumerate(cut.shots)]

    units = _units(monkeypatch, found, replace(cut, shots=tuple(shots)))

    assert [(unit.effect, unit.key) for unit in units] == [
        (OPENING, "shot-20"),
        (CROSSING, "shot-30"),
    ]


@pytest.mark.parametrize(
    ("found", "shot"),
    [
        (_between(0), {}),
        (through_an_opening("shot-3", "shot-5", BOX), {}),
        (through_an_opening("shot-3", "elsewhere", BOX), {}),
        (_between(3), {"moving": True}),
        (_between(3, behind_what_crosses, []), {}),
        (_between(3), {"overlap_after": 0.5}),
        (_between(3), {"card": "month_divider_06"}),
        (_between(3), {"taken_at": DAY}),
        (_between(3, behind_what_crosses), {"taken_at": DAY, "moving": True}),
        (_between(3), {"taken_at": None}),
    ],
    ids=["the first shot", "not neighbours", "not in the film", "into a video", "across a photo",
         "a fade", "a card", "one scene", "one scene in a video", "no date"],
)  # fmt: skip
def test_a_find_the_cut_does_not_allow_leaves_it_plain(monkeypatch, found, shot):
    cut = _cut()
    cut = replace(cut, shots=tuple(replace(one, **shot) for one in cut.shots))

    assert _units(monkeypatch, [found], cut) == ()


@pytest.mark.parametrize(("north", "joined"), [(0.001, 0), (0.2, 1)], ids=["there", "elsewhere"])
def test_another_place_on_the_same_day_is_another_scene(monkeypatch, north, joined):
    cut = _cut()
    shots = [replace(shot, taken_at=DAY, place=(50.0, 4.0)) for shot in cut.shots]
    shots[21] = replace(shots[21], place=(50.0 + north, 4.0))

    units = _units(monkeypatch, [_between(20)], replace(cut, shots=tuple(shots)))

    assert len(units) == joined


def test_shots_too_short_for_a_join_do_without(monkeypatch):
    cut = _cut()
    short = replace(cut, shots=tuple(replace(shot, seconds=1.2) for shot in cut.shots))
    crossing = _between(20, behind_what_crosses, [])
    moving = replace(
        short, shots=tuple(replace(shot, moving=n == 20) for n, shot in enumerate(short.shots))
    )

    units = _units(monkeypatch, [_between(3), crossing], moving)

    assert [unit.effect for unit in units] == [CROSSING]


def test_the_seed_of_the_film_is_the_seed_of_its_joins(monkeypatch):
    seeds = [_units(monkeypatch, [_between(3)], seed=n)[0].options["seed"] for n in (3, 3, 4)]

    assert seeds[0] == seeds[1] != seeds[2]


WALKER = {
    "boxes": [[at, 0.4, 0.4, 0.6, 0.8] for at in (-30, 60)],
    "outlines": [[at, packed_outline(np.ones((32, 32)))] for at in (-30, 60)],
}
MET = {"before": WALKER, "after": WALKER, "zooms": (1.2, 1.0), "spot": (0.5, 0.6)}


def _videos(cut, *moving, **shot):
    return replace(
        cut,
        shots=tuple(
            replace(one, moving=n in moving, **shot) if n in moving else one
            for n, one in enumerate(cut.shots)
        ),
    )


def test_somebody_walks_on_from_one_video_into_the_next(monkeypatch):
    units = _units(monkeypatch, [_between(20, carried_on, MET)], _videos(_cut(), 20, 21))

    assert [(unit.effect, unit.key) for unit in units] == [(CARRY_ON, "shot-20")]
    assert played_join(DrawnJoin(CARRY_ON, "x", units[0].options), Canvas(180, 320, 30.0))


def test_of_the_good_ones_the_film_gets_the_one_that_shows_most_time(monkeypatch):
    found = [
        replace(_between(10, carried_on, MET, worth=0.9), passed=(0.1, 40)),
        replace(_between(20, carried_on, MET, worth=0.7), passed=(0.5, 30)),
        replace(_between(30, carried_on, MET, worth=0.8), passed=(0.1, 90)),
    ]

    units = _units(monkeypatch, found, _videos(_cut(), 10, 11, 20, 21, 30, 31))

    assert [unit.key for unit in units] == ["shot-20"]


@pytest.mark.parametrize(
    ("births", "share"),
    [
        ((date(2029, 1, 1),), 0.5),
        ((date(1990, 1, 1),), 0.0126),
        ((date(1990, 1, 1), date(2029, 1, 1)), 0.5),
        ((), 0.0),
    ],
    ids=["a child of one", "a grown-up", "the youngest counts", "no birth date"],
)
def test_half_a_year_is_a_lot_at_one_and_little_at_forty(births, share):
    first, second = datetime(2030, 1, 1, 23), datetime(2030, 7, 2, 1)

    passed, days = time_passed(first, second, births)

    assert passed == pytest.approx(share, abs=0.002) and days == 182


@pytest.mark.parametrize("moving", [(), (20,), (21,)])
def test_nobody_walks_on_into_a_photo(monkeypatch, moving):
    assert _units(monkeypatch, [_between(20, carried_on, MET)], _videos(_cut(), *moving)) == ()


def test_a_video_shorter_than_the_change_is_not_walked_into(monkeypatch):
    """The change shows over two seconds of both videos, and each has to have been seen by then."""
    found = [_between(20, carried_on, MET)]

    assert _units(monkeypatch, found, _videos(_cut(), 20, 21))
    assert not _units(monkeypatch, found, _videos(_cut(), 20, 21, seconds=1.0))


def test_shots_shown_together_are_of_the_days_they_were_taken(monkeypatch):
    """A themed passage puts shots of several days at one place of the film."""
    cut = _videos(_cut(), 20, 21)
    shots = [
        replace(shot, taken_at=cut.shots[21].taken_at, moved_from=shot.taken_at)
        if n in (20, 21)
        else shot
        for n, shot in enumerate(cut.shots)
    ]

    assert _units(monkeypatch, [_between(20, carried_on, MET)], replace(cut, shots=tuple(shots)))
