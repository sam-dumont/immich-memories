"""How long a photo stays in a film, by how lively the film's shots look."""

from __future__ import annotations

import pytest

from immich_memories.analysis.film.photo_pace import (
    film_energy,
    paced_photo_seconds,
    photo_seconds_of,
    quicker_photos,
)
from tests.shot_looks import PLAY, POSED, SPORT, looks


def test_the_liveliest_film_shows_a_photo_for_five_sixths_of_its_time():
    assert paced_photo_seconds(4.0, 1.0) == pytest.approx(3.35, abs=0.01)


def test_a_film_a_little_livelier_than_medium_gets_photos_a_little_shorter():
    assert 3.35 < paced_photo_seconds(4.0, 0.6) < 4.0


@pytest.mark.parametrize("energy", [0.0, 0.3, 0.5])
def test_a_calm_or_medium_film_keeps_the_setting(energy: float):
    assert paced_photo_seconds(4.0, energy) == 4.0


@pytest.mark.parametrize("setting", [1.0, 2.0, 3.0, 6.0])
def test_the_owners_photo_time_is_the_most_a_photo_ever_gets(setting: float):
    assert all(paced_photo_seconds(setting, energy / 10) <= setting for energy in range(11))


def test_a_shot_nobody_could_read_is_neither_calm_nor_lively():
    assert film_energy([], {}) == film_energy(["a", "b"], {}) == 0.5
    assert film_energy(["a", "b"], {"a": looks(1.0)}) == pytest.approx(0.75)


@pytest.mark.parametrize(("look", "quicker"), [(SPORT, True), (PLAY, True), (POSED, False)])
def test_only_a_lively_cut_is_planned_again(look: float, quicker: bool):
    asked = quicker_photos(["a", "b"], 4.0, lambda shots: {shot: looks(look) for shot in shots})

    assert (asked is not None and asked < 4.0) is quicker


def test_a_plan_says_the_time_its_photos_got():
    assert photo_seconds_of({}, 4.0) == 4.0
    assert photo_seconds_of({"photo_seconds": 3.35}, 4.0) == 3.35
