"""What a holiday film is about, for a cut being made and for one made before cuts kept it."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import TYPE_CHECKING, Any

from immich_memories.home_country import home_country, known_home_country
from immich_memories.memory_types.date_builders import (
    KNOWN_HOLIDAYS,
    WORLDWIDE_HOLIDAYS,
    holiday_of_window,
    holidays_of,
    public_holiday_name,
    resolve_holiday,
)
from immich_memories.memory_types.factory import holiday_label

if TYPE_CHECKING:
    from immich_memories.config.loader import Config


def holiday_params_for(memory_type: str | None, holiday: str | None, config: Config) -> dict:
    """What a holiday film is about: the holiday, the home country that dates and names it,
    and the household's own name for a day of its own (`automation.extra_holidays`)."""
    if memory_type != "holiday":
        return {}
    params = {"country": home_country(config), "holiday": holiday}
    for entry in config.automation.extra_holidays:
        month_day, _, name = entry.partition(":")
        if holiday and month_day.strip() == holiday.strip():
            params["holiday_name"] = name.strip()
    return params


def holiday_name_on(day: date, config: Config, locale: str) -> str | None:
    """The holiday that falls on ``day``, named in ``locale``'s language, or None.

    The app's own holidays, then the home country's calendar, then the household's own days
    (`automation.extra_holidays`), whose name is the one they typed. Holidays that move by
    country are left out while the home country is unknown, and a calendar that does not speak
    the language names nothing: an English name on a Czech film is worse than the day's date.
    """
    country = known_home_country(config)
    for key in KNOWN_HOLIDAYS if country else WORLDWIDE_HOLIDAYS:
        try:
            falls_on = resolve_holiday(key, day.year, country=country or "US")
        except ValueError:  # the country does not keep it
            continue
        if falls_on == day:
            return holiday_label(key, day.year, locale, country=country or "US")
    public = holidays_of(day.year, country).get(day) if country else None
    if (
        country
        and public
        and (spoken := public_holiday_name(public, day.year, country, locale, spoken_only=True))
    ):
        return spoken
    for entry in config.automation.extra_holidays:
        month_day, _, name = entry.partition(":")
        if name.strip() and resolve_holiday(month_day, day.year) == day:
            return name.strip()
    return None


def with_the_cuts_holiday(
    params: Mapping[str, Any],
    *,
    memory_type: str | None,
    start: date | None,
    end: date | None,
    config: Config,
) -> dict[str, Any]:
    """A cut's memory parameters, with the holiday a holiday cut made before cuts kept it lacks.

    Such a cut stores only its span, and a span built around a holiday says which one; without
    it a render or an upload titled the film by its dates ("December 2021 to December 2025").
    """
    kept = dict(params)
    if memory_type != "holiday" or kept.get("holiday") or start is None or end is None:
        return kept
    country = kept.get("country") or home_country(config)
    holiday = holiday_of_window(start, end, country=country)
    if holiday is None:
        return kept
    return holiday_params_for(memory_type, holiday, config) | kept | {"holiday": holiday}


def kept_title_stands(
    kept_params: Mapping[str, Any], *, memory_type: str | None, source: str | None
) -> bool:
    """Whether a cut's kept title still names the film on a later render or upload.

    A holiday cut that did not keep its holiday was titled before the app titled holidays
    itself: by the model or the date template, as a season ("Été 2022-2026") or a span of
    months. Its holiday is read back from its window instead (`with_the_cuts_holiday`), and
    the title is the holiday's. A title somebody typed always stands.
    """
    stale = memory_type == "holiday" and not kept_params.get("holiday")
    return not stale or source == "override"
