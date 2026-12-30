"""Photos too short for a long fade, over many days, make a film of about the length asked."""

from __future__ import annotations

import pytest

from tests.features.cli_harness import film_facts
from tests.integration.features.real_editor import generate, home_on

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("generate.photo-duration"),
]


# The titles, the ending and the month cards may come on top, as in any film.
@pytest.mark.parametrize(("asked", "at_most"), [(30, 44), (60, 74)])
def test_short_photos_over_many_days_make_a_film_of_the_length_asked(
    tmp_path, fake_immich, outbound_trap, asked, at_most
):
    """Their fades are short too; planned as long ones, they left room for a film half as long
    again, which the check of the finished film then refused."""
    film = generate(
        home_on(tmp_path, fake_immich, outbound_trap.env()),
        *("--memory-type", "year_in_review", "--year", "2025", "--duration", str(asked)),
        *("--include-photos", "--photo-duration", "2.0", "--no-music"),
    )

    assert film_facts(film.film).duration < at_most
