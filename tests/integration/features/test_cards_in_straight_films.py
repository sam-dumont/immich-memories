"""Cards in a film that cuts straight, and the place cards of a trip, over the film's own pictures.

Read in the frames of finished films, like `test_cards_over_pictures`, which says how.
"""

from __future__ import annotations

import pytest

from immich_memories.ending_timing import ENDING_SECONDS
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap, UserHome
from tests.integration.features.card_films import (
    MONTHS,
    RENDER,
    YEAR,
    Seen,
    alike,
    assert_over_their_pictures,
    cards_of,
    home_with_months,
    rendered_again,
)
from tests.integration.features.real_editor import EditedFilm, generate

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.fixture(scope="module")
def home(tmp_path_factory, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap):
    root = tmp_path_factory.mktemp("straight-cards")
    with home_with_months(root, fake_immich, outbound_trap) as made:
        yield made


@pytest.fixture(scope="module")
def straight(home: UserHome) -> EditedFilm:
    """A year in English that cuts straight between its shots."""
    return generate(
        home, "--memory-type", "year_in_review", "--year", YEAR, "--duration", "60",
        "--transition", "cut", *RENDER,
    )  # fmt: skip


# WHY a second language: how much of a card its word covers changes with the month's name, and what
# is measured here must not.
@pytest.mark.feature("titles.over-pictures")
@pytest.mark.parametrize("language", ["en", "fr"])
def test_a_film_that_cuts_straight_still_goes_softly_into_each_card(
    home: UserHome, straight: EditedFilm, language: str
):
    """What a film with effects does when nobody chose how its shots join."""
    speaks = {"IMMICH_MEMORIES_TITLE_SCREENS__LOCALE": language}
    seen = Seen.of(
        straight.film
        if language == "en"
        else rendered_again(home, straight.run_id, "--transition", "cut", **speaks)
    )
    way = round(0.5 * seen.fps)
    detail = [seen.detail_around_words(frame) for frame in range(len(seen.frames))]

    def was_sharp(frame: int) -> bool:
        """A card's own blur has a little detail to lose too, as one picture makes way."""
        return detail[frame] > 0.5 * max(detail[max(0, frame - 3 * way) : frame + 1])

    def loses_focus(over: int) -> list[int]:
        """Where the same scene is out of focus this many frames later, before the ending."""
        soft = [
            frame
            for frame in range(over, len(detail) - round(ENDING_SECONDS * seen.fps))
            if detail[frame] < 0.6 * detail[frame - over]
            and alike(seen.frames[frame - over], seen.frames[frame]) > 0.85
        ]
        return [frame for n, frame in enumerate(soft) if n == 0 or frame - soft[n - 1] > way]

    assert loses_focus(1) == [], "a shot jumps into the blur of its card"
    assert len([at for at in loses_focus(way) if was_sharp(at - way)]) == len(MONTHS)
    assert seen.empty() == []


@pytest.mark.feature("titles.over-pictures")
def test_place_cards_of_a_trip_lie_over_its_pictures(home: UserHome):
    trip = generate(
        home, "--memory-type", "trip", "--year", YEAR, "--near-date", f"{YEAR}-07-20",
        "--duration", "45", *RENDER,
    )  # fmt: skip
    seen = Seen.of(trip.film)
    plain = Seen.of(rendered_again(home, trip.run_id, IMMICH_MEMORIES_EFFECTS__ENABLED="false"))

    cards = cards_of(plain)
    assert cards
    assert seen.empty() == []
    assert_over_their_pictures(seen, cards)
