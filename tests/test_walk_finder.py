"""Two videos of a cut in which somebody walks on: found on the files, up to a join to draw."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from immich_memories.analysis.clips.walk_readings import WalkReadings
from immich_memories.analysis.dynamic import unready
from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.found_joins import found_joins
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.walk_finder import MovingVideo
from immich_memories.api.models import Person
from immich_memories.processing.drawn_joins import CARRY_ON
from immich_memories.processing.join_canvas import Canvas
from immich_memories.processing.join_carry_on import CarryOn
from tests.annotation_rows import annotation_store
from tests.conftest import make_asset
from tests.walking_figures import (
    OTHER_COAT,
    STRIDE,
    FindsTheFigure,
    save_video,
    walk_away,
    walk_past,
)

DAY = datetime(2030, 6, 1, 12)
FILM = FilmContext(Path(), "year_in_review", (), orientation="portrait")
SECONDS = 10.0
WINTER = {"phase": 0.4, "place": (0.45, 0.3, 0.5)}
LOOKS = dict.fromkeys(
    ("spring", "goes-further", "standing", "waiting", "stiff", "away"), "CsgeKA=="
) | {
    "winter-coat": "yBQeKA==",
    "winter-away": "yBQeKA==",
    "winter-back": "yBQeKA==",
    "winter": "yBQeKA==",
}


@pytest.fixture(autouse=True)
def ready(monkeypatch):
    """No film uses this join yet; what finds it has to keep working."""
    monkeypatch.setattr(unready, "NOT_READY", unready.NOT_READY - {CARRY_ON})


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    folder = tmp_path_factory.mktemp("videos")
    frames = {
        "spring": walk_past(SECONDS, (170, 120, 90)),
        "standing": walk_past(SECONDS, (170, 120, 90), speed=0.0),
        "waiting": walk_past(SECONDS, (170, 120, 90), speed=0.0, swing=0.0),
        "stiff": walk_past(SECONDS, (170, 120, 90), swing=0.0),
        "away": walk_away(SECONDS, (170, 120, 90)),
        "winter-away": walk_away(SECONDS, (200, 205, 215)),
        "winter": walk_past(SECONDS, (200, 205, 215), **WINTER),
        "winter-coat": walk_past(SECONDS, (200, 205, 215), **WINTER, coat=OTHER_COAT),
    }
    # As large as in the winter for the first seconds, and further away from then on.
    frames["goes-further"] = np.concatenate(
        [
            walk_past(5.8, (170, 120, 90), place=(0.45, 0.3, 0.5)),
            walk_past(SECONDS - 5.8, (170, 120, 90), place=(0.45, 0.3, 0.37)),
        ]
    )
    frames["winter-back"] = frames["winter"][:, :, ::-1].copy()
    return {name: save_video(folder / f"{name}.mp4", f).read_bytes() for name, f in frames.items()}


class _Film:
    """A cut of a photo and two videos, and what was opened for it."""

    def __init__(self, files, one="spring", other="winter", **more):
        self.eyes, self.opened = FindsTheFigure(), set()
        videos = {name: self._video(name, **more) for name in (one, other)}
        shots = [CutShot("first", 4.0, taken_at=DAY)] + [
            CutShot(name, 4.0, moving=True, taken_at=DAY + timedelta(days=30 * n))
            for n, name in enumerate((one, other), 1)
        ]

        def read(asset_id, start, length):
            self.opened.add(asset_id)
            return files[asset_id][start : start + length], len(files[asset_id])

        self.cut = SettledCut(
            tuple(shots),
            7.5,
            video=videos.get,
            walks=WalkReadings(annotation_store(), read, lambda: self.eyes),
        )

    @staticmethod
    def _video(name, spoken=(), people=None, looks=None, window=(3.0, 7.0)):
        asset = make_asset(name)
        asset.thumbhash = (LOOKS if looks is None else looks).get(name)
        name = "kit" if people is None else people.get(name)
        person = Person(id=name, birthDate=datetime(2029, 1, 1)) if name else None
        return MovingVideo(asset, window, SECONDS, spoken, person)

    def shots(self, *changes):
        shots = [replace(s, **c) for s, c in zip(self.cut.shots, changes, strict=True)]
        self.cut = replace(self.cut, shots=tuple(shots))
        return self

    def joins(self, film=FILM):
        return (
            DynamicStep(3, (found_joins(film),)).plan(self.cut).units if found_joins(film) else ()
        )


def test_the_two_meet_in_the_same_step_at_one_place(files):
    [unit] = _Film(files).joins()

    assert unit.effect == CARRY_ON and unit.chosen == ("spring", "winter")
    (start, leaves), (comes, end) = unit.options["windows"]
    assert leaves - start == pytest.approx(4) and end - comes == pytest.approx(4)
    # Both legs are at the same moment of the step, or at its mirror image.
    apart = (comes + 0.4 * STRIDE - leaves) % (STRIDE / 2)
    assert min(apart, STRIDE / 2 - apart) < 0.1


@pytest.mark.parametrize("stars", [(True, True), (True, False), (False, True), (False, False)])
def test_starred_or_not_both_stay_whole_shots_of_the_film(files, stars):
    """A star keeps a video in the film and in its place; which seconds of it play may shift."""
    before_words, after_words = (0.2, 0.9), (9.2, 9.8)
    film = _Film(files, spoken=(before_words, after_words))
    film.shots({}, *({"favourite": star} for star in stars))

    plan = DynamicStep(3, (found_joins(FILM),)).plan(film.cut)

    [unit] = plan.units
    assert unit.effect == CARRY_ON and unit.chosen == ("spring", "winter")
    for start, end in unit.options["windows"]:
        assert end - start == pytest.approx(4)
        for first, last in (before_words, after_words):
            assert not any(first < edge < last for edge in (start, end))


def test_better_moments_without_room_do_not_hide_one_that_has_room(files):
    """The film shows six seconds of it, so the cut can't be in its first six: there they are of one
    size, and every step of them looks better than the later ones."""
    [unit] = _Film(files, "goes-further", window=(2.0, 8.0)).joins()

    (start, leaves), _ = unit.options["windows"]
    assert leaves - start == pytest.approx(6) and start >= 0


def test_another_coat_changes_nothing(files):
    """What goes on from one video into the next is the walk, not what they wear."""
    [usual], [unit] = (_Film(files, other=other).joins() for other in ("winter", "winter-coat"))

    # They walk evenly, so every step is as good a moment: what counts is that both are in it.
    steps = [
        found.options["windows"][1][0] - found.options["windows"][0][1] for found in (unit, usual)
    ]
    apart = (steps[0] - steps[1]) % (STRIDE / 2)
    assert min(apart, STRIDE / 2 - apart) < 0.14


def test_the_same_coat_is_not_enough(files):
    """Somebody who only stands there in it does something else than somebody who walks."""
    still = _Film(files, "waiting")

    assert not still.joins() and still.opened == {"waiting", "winter"}


def test_two_that_go_opposite_ways_are_not_joined(files):
    apart = _Film(files, other="winter-back")

    assert not apart.joins() and apart.opened == {"spring", "winter-back"}


def test_two_that_go_another_way_are_not_joined(files):
    """The step is the same, but they come along sideways and then walk away."""
    apart = _Film(files, other="winter-away")

    assert not apart.joins() and apart.opened == {"spring", "winter-away"}


def test_two_that_both_walk_away_are_joined(files):
    [unit] = _Film(files, "away", "winter-away").joins()

    assert unit.effect == CARRY_ON and unit.chosen == ("away", "winter-away")


def test_the_join_can_be_drawn(files):
    [unit] = _Film(files).joins()
    drawing = CarryOn(Canvas(270, 480, 30.0), unit.options)
    old, new = (np.full((480, 270, 3), value, np.uint8) for value in (40, 220))

    halfway = drawing.draw(old, new, 5.0, np.empty_like(old))

    # The next scene is on the ground they walk on, and the old one still behind them.
    assert halfway[400, 121].mean() > 180 and halfway[10, 121].mean() < 80


@pytest.mark.parametrize(
    "changes",
    [
        ({}, {}, {"taken_at": DAY + timedelta(days=30, hours=1)}),
        ({}, {}, {"taken_at": DAY + timedelta(days=20)}),
        ({}, {}, {"moving": False}),
        ({}, {}, {"card": "month"}),
    ],
    ids=["the same scene", "back in time", "a photo", "a card between"],
)
def test_shots_that_cannot_be_joined_are_not_opened(files, changes):
    film = _Film(files).shots(*changes)

    assert not film.joins() and not film.opened


@pytest.mark.parametrize(
    "more",
    [
        {"people": {"spring": "kit", "winter": "remy"}},
        {"people": {"spring": "kit"}},
        {"people": {}},
        {"looks": {"spring": "CsgeKA==", "winter": "CcgeKA=="}},
        {"looks": {"spring": "CsgeKA=="}},
    ],
    ids=[
        "two people",
        "one unknown",
        "both unknown",
        "one recording twice",
        "no look",
    ],
)
def test_videos_that_say_something_else_are_not_opened(files, more):
    film = _Film(files, **more)

    assert not film.joins() and not film.opened


def test_somebody_who_walks_on_the_spot_goes_nowhere(files):
    """The same steps as in the other video, in front of a wall that stays where it is."""
    still = _Film(files, "standing")

    assert not still.joins() and still.opened == {"standing", "winter"}


def test_two_that_hardly_meet_are_not_joined(files):
    """They go along in both, but one glides with its legs together: the steps are not the same."""
    apart = _Film(files, "stiff")

    assert not apart.joins() and apart.opened == {"stiff", "winter"}


def test_a_sentence_is_not_cut(files):
    assert not _Film(files, spoken=((0.0, 10.0),)).joins()


def test_a_film_of_another_shape_shows_them_uncut(files):
    assert not _Film(files).joins(replace(FILM, orientation="landscape"))


def test_without_the_models_the_film_is_as_it_was(files):
    film = _Film(files)
    film.eyes = None

    assert not film.joins() and not film.opened


def test_the_log_says_what_was_looked_at(files, caplog):
    with caplog.at_level(logging.INFO):
        _Film(files).joins()

    said = [r.message for r in caplog.records if r.message.startswith("Somebody may walk on")]
    assert len(said) == 1 and "1 pair(s) of videos: 1 of them fit" in said[0]
