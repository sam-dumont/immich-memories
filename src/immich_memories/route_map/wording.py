"""The few words on a route map, in the film's language."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from babel.units import format_unit

from immich_memories.i18n import film_babel_locale, film_text, film_text_n, written_day
from immich_memories.route_map.scene import Words
from immich_memories.tracks.figures import Figures


def words_for(
    day: date,
    figures: Figures,
    locale: str,
    *,
    journey: Sequence[date] = (),
    total: Figures | None = None,
) -> Words:
    """ "Day 3" for a day of a `journey`, the date for any other; what it was long and high.

    The map that closes the journey says its `total` at the end.
    """
    numbers = _numbers(figures, locale)
    if not journey:
        return Words(written_day(day, locale), numbers)
    title = film_text("route.day", locale, n=(day - journey[0]).days + 1)
    if total is None:
        return Words(title, numbers)
    whole = (film_text_n("trip.days", len(journey), locale), _numbers(total, locale))
    return Words(title, numbers, whole)


def _numbers(figures: Figures, locale: str) -> str:
    where = film_babel_locale(locale)
    kilometres = figures.metres / 1000
    shape = "#,##0.0" if kilometres < 10 else "#,##0"
    text = format_unit(kilometres, "length-kilometer", "short", format=shape, locale=where)
    if figures.climb is not None and figures.climb >= 50:
        high = format_unit(
            round(figures.climb, -1), "length-meter", "short", format="#,##0", locale=where
        )
        text += f" · +{high}"
    # Narrow spaces have no glyph in some title fonts.
    return text.replace("\u202f", " ").replace("\xa0", " ")
