"""Memory type title generation helpers."""

from __future__ import annotations

from datetime import date

from immich_memories.i18n import full_date, month_name_forms
from immich_memories.i18n_places import cast_list
from immich_memories.titles.text_builder import (
    SelectionType,
    TitleInfo,
    generate_date_range_title,
    get_season_name,
    title_pattern,
)


def generate_season_title(
    season: str | None,
    year: int | None,
    end_year: int | None,
    person_name: str | None,
    locale: str,
) -> TitleInfo:
    """Generate title for a season memory."""
    if season is None or year is None:
        raise ValueError("Season and year required for season selection")
    season_name = get_season_name(season, locale)
    if end_year and end_year != year:
        main_title = title_pattern(
            "season_year_span",
            locale,
            season=season_name,
            start_year=year,
            end_year=end_year,
            end_year_short=f"{end_year % 100:02d}",
        )
    else:
        main_title = title_pattern("season_year", locale, season=season_name, year=year)
    return TitleInfo(
        main_title=main_title,
        subtitle=person_name,
        selection_type=SelectionType.SEASON,
    )


def generate_person_spotlight_title(
    year: int | None,
    person_name: str | None,
    locale: str,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> TitleInfo:
    """Title a person spotlight: a year with the person, or the person over several years.

    A film over several years, usually from a birth date to today, is titled by its span
    under the person's name ("Kit · March 2019 to October 2026"), the period a dateless
    film of several people shows too.
    """
    if year is None and start_date is not None and end_date is not None:
        return generate_date_range_title(start_date, end_date, person_name, locale)
    if year is None:
        raise ValueError("Year required for person spotlight selection")
    subtitle = None
    if person_name:
        subtitle = title_pattern("person_spotlight_subtitle", locale, person=person_name)
    return TitleInfo(
        main_title=str(year),
        subtitle=subtitle,
        selection_type=SelectionType.PERSON_SPOTLIGHT,
    )


def generate_multi_person_title(
    year: int | None,
    person_names: list[str] | None,
    locale: str,
) -> TitleInfo:
    """Generate title for a multi-person memory."""
    if year is None:
        raise ValueError("Year required for multi-person selection")
    subtitle = cast_list(person_names, locale) if person_names else None
    return TitleInfo(
        main_title=str(year),
        subtitle=subtitle,
        selection_type=SelectionType.MULTI_PERSON,
    )


def generate_on_this_day_title(
    start_date: date | None,
    locale: str,
    end_date: date | None = None,
) -> TitleInfo:
    """Title an On This Day memory by its anniversary ("October 15").

    The film's span is padded by a day either side of the anniversary in every year it
    searches, so its first day is the day before; the anniversary is read off both ends.
    """
    from immich_memories.memory_types.date_builders import on_this_day_anniversary

    if start_date is None:
        raise ValueError("Start date required for On This Day selection")
    day = on_this_day_anniversary(start_date, end_date)
    forms = month_name_forms(day.month, locale)
    main_title = title_pattern("on_this_day", locale, day=day.day, **forms)
    subtitle = title_pattern("on_this_day_subtitle", locale)
    return TitleInfo(
        main_title=main_title,
        subtitle=subtitle,
        selection_type=SelectionType.ON_THIS_DAY,
    )


def generate_special_day_title(start_date: date | None, locale: str) -> TitleInfo:
    """Title one day by its own date ("June 24, 2021"), never by the month it fell in.

    A day's run can end past midnight; it is dated by the day it began.
    """
    if start_date is None:
        raise ValueError("Start date required for special day selection")
    return TitleInfo(
        main_title=full_date(start_date, locale), selection_type=SelectionType.SPECIAL_DAY
    )
