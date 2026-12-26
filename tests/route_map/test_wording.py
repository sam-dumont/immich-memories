"""The words on a route map."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from immich_memories.i18n import film_text
from immich_memories.route_map.wording import words_for
from immich_memories.tracks.figures import Figures, together

DAY = date(2024, 5, 4)
RIDDEN = Figures(18_240.0, 1_237.0, 9000.0, 7200.0)


def test_an_outing_says_its_date_and_how_long_and_high_it_was():
    words = words_for(DAY, RIDDEN, "en")
    assert (words.title, words.numbers) == ("4 May", "18 km · +1,240 m")
    assert words.closing is None


def test_what_isnt_known_isnt_said():
    assert words_for(DAY, replace(RIDDEN, climb=None), "en").numbers == "18 km"


def test_a_day_of_a_journey_is_counted_rest_days_too():
    later = date(2024, 5, 7)
    flat = Figures(7_450.0, 10.0, None, None)
    words = words_for(later, flat, "fr", journey=[DAY, later], total=together([RIDDEN, flat]))
    assert (words.title, words.numbers) == ("Jour 4", "7,4 km")
    assert words.closing == ("2 jours", "26 km · +1 250 m")


@pytest.mark.parametrize(
    "locale",
    [
        "en",
        "fr",
        "de",
        "es",
        "it",
        "nl",
        "pt_PT",
        "pt_BR",
        "pl",
        "cs",
        "sv",
        "ru",
        "ja",
        "ko",
        "zh_Hans",
    ],
)
def test_every_language_counts_the_days(locale):
    assert "3" in film_text("route.day", locale, n=3)
    assert film_text("route.day", locale, n=3) != "route.day"
