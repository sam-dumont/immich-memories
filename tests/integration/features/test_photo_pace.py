"""A lively film may shorten its photos for what is added; it has the shots of a calm one.

From the user's `generate` to the finished file. The picture encoder is a download, so its answer
is scripted: all shots look calm, or all look lively. The rest is the app's own.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import cache, partial

import pytest
import yaml

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap, film_facts
from tests.integration.features.film_slice import click_track
from tests.integration.features.real_editor import EditedFilm, generate, home_on
from tests.integration.features.scripted_preparation import (
    NO_GROUPS,
    run_prepared,
    shots_that_look,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.pace"),
]

_FILM = ("--memory-type", "year_in_review", "--year", "2025", "--duration", "30")
_FULL_SECONDS = 4.0
_LIVELIEST_SECONDS = 3.35


@pytest.fixture(scope="module")
def film_that_looks(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Callable[..., EditedFilm]:
    """The library's film with effects on, all of its shots looking calm or all lively."""

    @cache
    def film(answer: str, photos: float = _FULL_SECONDS, effects: bool = True) -> EditedFilm:
        home = home_on(tmp_path_factory.mktemp(answer), fake_immich, outbound_trap.env())
        config = yaml.safe_load(home.config_path.read_text())
        home.write_config(config | {"effects": {"level": "auto" if effects else "off"}})
        song = home.root / "clicks.wav"
        click_track(song, bpm=120.0)
        return generate(
            home,
            *_FILM,
            *("--include-photos", "--photo-duration", str(photos), "--music", str(song)),
            runner=partial(run_prepared, before=NO_GROUPS + shots_that_look(answer)),
        )

    return film


def _shots(film: EditedFilm) -> list[str]:
    return [row["asset_id"] for row in film.carriers]


def test_a_lively_film_has_the_shots_and_the_length_of_a_calm_one(film_that_looks):
    calm, lively = film_that_looks("calm"), film_that_looks("lively")

    assert calm.plan.get("photo_seconds") is None
    assert lively.plan["photo_seconds"] == pytest.approx(_LIVELIEST_SECONDS, abs=0.01)
    assert _shots(lively) == _shots(calm)
    assert film_facts(lively.film).duration == pytest.approx(
        film_facts(calm.film).duration, abs=2.0
    )


def test_the_cuts_of_a_lively_film_are_on_the_beat(film_that_looks):
    said = film_that_looks("lively").output

    [(on_beat, joins)] = re.findall(r"Cuts on the beat: (\d+) of (\d+) joins", said)
    assert int(on_beat) >= int(joins) - 1


def test_a_photo_time_set_shorter_is_never_made_longer(film_that_looks):
    film = film_that_looks("lively", photos=2.0)

    assert film.plan["photo_seconds"] < 2.0


@pytest.mark.parametrize("effects", [True, False])
def test_short_photos_over_many_days_make_a_film_of_the_length_asked(film_that_looks, effects):
    """Their fades are short too; planned as long ones, they left room for a film half as long
    again, which the check of the finished film then refused."""
    film = film_that_looks("calm", photos=2.0, effects=effects)

    # The titles, the ending and the month cards may come on top, as in any film.
    assert film_facts(film.film).duration < 45


def test_without_effects_a_lively_film_keeps_its_photo_time(film_that_looks):
    film = film_that_looks("lively", effects=False)

    assert film.plan.get("photo_seconds") is None
