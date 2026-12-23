"""Date range builders for memory types.

Provides functions to build DateRange objects for seasons, months,
and "on this day" lookbacks.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta

from immich_memories.timeperiod import DateRange, birthday_year, same_day_in_year

# Northern hemisphere season definitions: season -> (start_month, end_month)
# Winter spans two calendar years (Dec of year to Feb of year+1).
_NORTH_SEASONS: dict[str, tuple[int, int]] = {
    "spring": (3, 5),
    "summer": (6, 8),
    "fall": (9, 11),
    "winter": (12, 2),
}

# Southern hemisphere swaps: north summer <-> south winter, etc.
_SOUTH_SWAP: dict[str, str] = {
    "spring": "fall",
    "summer": "winter",
    "fall": "spring",
    "winter": "summer",
}

_VALID_SEASONS = {"spring", "summer", "fall", "autumn", "winter"}
_VALID_HEMISPHERES = {"north", "south"}


def build_season(
    season: str,
    year: int,
    hemisphere: str = "north",
) -> DateRange:
    """Build a DateRange for a meteorological season.

    Args:
        season: One of "spring", "summer", "fall"/"autumn", "winter".
        year: The year. For winter, this is the start year (Dec).
        hemisphere: "north" or "south". Southern reverses seasons.

    Returns:
        DateRange covering the full season.

    Raises:
        ValueError: If season or hemisphere is invalid.
    """
    season = season.lower()
    hemisphere = hemisphere.lower()

    if season not in _VALID_SEASONS:
        raise ValueError(
            f"Invalid season: '{season}'. Expected one of: {', '.join(sorted(_VALID_SEASONS))}"
        )
    if hemisphere not in _VALID_HEMISPHERES:
        raise ValueError(f"Invalid hemisphere: '{hemisphere}'. Expected 'north' or 'south'")

    # Normalize "autumn" to "fall"
    if season == "autumn":
        season = "fall"

    # Southern hemisphere: swap to the corresponding northern season
    if hemisphere == "south":
        season = _SOUTH_SWAP[season]

    start_month, end_month = _NORTH_SEASONS[season]

    # Handle winter spanning two years
    end_year = year + 1 if start_month > end_month else year

    last_day = calendar.monthrange(end_year, end_month)[1]

    return DateRange(
        start=datetime(year, start_month, 1, 0, 0, 0),
        end=datetime(end_year, end_month, last_day, 23, 59, 59),
    )


def season_of_window(start: date, end: date, hemisphere: str | None) -> str | None:
    """The season a window covers exactly, as the home's hemisphere names it, else None.

    Exactly means first day of the season's first month to last day of its last
    month ("summer" for 1 June to 31 August in the north, and for 1 December to
    the end of February in the south). No hemisphere, no season: the same months
    are two different seasons depending on where home is.
    """
    if hemisphere not in _VALID_HEMISPHERES:
        return None
    for name in ("spring", "summer", "fall", "winter"):
        window = build_season(name, start.year, hemisphere)
        if (window.start.date(), window.end.date()) == (start, end):
            return name
    return None


def build_month(month: int, year: int) -> DateRange:
    """Build a DateRange for a full calendar month.

    Args:
        month: Month number (1-12).
        year: The year.

    Returns:
        DateRange covering the full month.

    Raises:
        ValueError: If month is not 1-12.
    """
    if month < 1 or month > 12:
        raise ValueError(f"Invalid month: {month}. Expected a value between 1 and 12.")

    last_day = calendar.monthrange(year, month)[1]

    return DateRange(
        start=datetime(year, month, 1, 0, 0, 0),
        end=datetime(year, month, last_day, 23, 59, 59),
    )


def build_on_this_day(
    target_date: date,
    years_back: int | None = None,
) -> list[DateRange]:
    """Build a list of +/-1 day ranges for each previous year.

    For each year going back from target_date, creates a range from
    (target_date - 1 day) to (target_date + 1 day) in that year.

    Args:
        target_date: The reference date (e.g., today).
        years_back: How many years to look back. None = all years (30-year max).
            Explicit 0 or negative returns empty.

    Returns:
        List of DateRange objects, most recent year first.
    """
    # WHY: 30-year max covers most personal photo libraries without excessive API calls
    effective_years_back = years_back if years_back is not None else 30
    if effective_years_back <= 0:
        return []

    return [
        day_with_neighbours(same_day_in_year(target_date, target_date.year - i))
        for i in range(1, effective_years_back + 1)
    ]


def on_this_day_anniversary(start: date, end: date | None) -> date:
    """The day an On This Day film looks back to, read off the span it covers.

    The span runs from the day before the anniversary in the earliest year to the day
    after it in the latest (`day_with_neighbours`), so the anniversary is the day both ends
    sit one day from. A span that is the anniversary itself, with no day either side, is
    taken as written.
    """
    if end is None:
        return start
    before_end = end - timedelta(days=1)
    after_start = start + timedelta(days=1)
    padded = (after_start.month, after_start.day) == (before_end.month, before_end.day)
    return before_end if padded else start


def day_with_neighbours(center: date) -> DateRange:
    """The day and the one either side of it, a day remembered across the years."""
    day_before = _subtract_one_day(center)
    day_after = _add_one_day(center)
    return DateRange(
        start=datetime(day_before.year, day_before.month, day_before.day, 0, 0, 0),
        end=datetime(day_after.year, day_after.month, day_after.day, 23, 59, 59),
    )


# The birthdays film lists the birthday being celebrated first and the earlier ones after it,
# so this is where the expected-sparse tail of the list begins. A caller reporting
# per-window emptiness needs it: an empty celebrated birthday is worth a warning, a
# handful of empty earlier birthdays is what a library looks like.
BIRTHDAY_HISTORY_FROM = 1


def build_birthday_windows(
    birthday: date,
    year: int | None = None,
    years_back: int | None = None,
    today: date | None = None,
) -> list[DateRange]:
    """The windows of a film anchored on a birthday, most recent first.

    Two films, never mixed. The birthday film is the year from the previous birthday
    through the one being celebrated, both parties included, and nothing from earlier
    years. With
    ``years_back``, the birthdays film instead: that birthday and each of the
    ``years_back`` before it, ±1 day, the shape On This Day builds (leap day
    included), and no rolling year.

    ``year`` names the birthday celebrated rather than a calendar year to run
    forward from. With no year the most recent birthday on or before ``today``
    is the one celebrated, so a run in August is still about February's, and a
    run on the day itself is about that morning's party. A year the caller named
    is a choice and is honoured even if it has not happened yet — the same rule
    ``build_holiday`` follows.

    Most recent first, so the display span the callers derive as
    ``ranges[-1].start`` to ``ranges[0].end`` reaches from the oldest birthday
    to the one celebrated.
    """
    celebrated = (
        same_day_in_year(birthday, year)
        if year is not None
        else _last_occurrence(birthday, today or date.today())
    )
    if (years_back or 0) <= 0:
        return [birthday_year(birthday, celebrated.year)]
    return [day_with_neighbours(celebrated), *build_on_this_day(celebrated, years_back)]


def birthdays_params(birthday: object, years_back: int | None) -> dict[str, int]:
    """What a run records when it asked for the birthdays film rather than the year.

    The title spans the years its cut shows and the length is a holiday's, so both read
    ``birthday_years_back`` off the run's preset params; a birthday film carries nothing.
    """
    if not birthday or years_back is None or years_back <= 0:
        return {}
    return {"birthday_years_back": years_back}


def celebrated_day(end: date, preset_params: dict) -> date:
    """The birthday a film celebrates, read off the end of its span.

    The birthday film's year ends on the party (and starts on the one before); the birthdays film's last window is the
    party ±1 day, so its span ends the day after.
    """
    return end - timedelta(days=1) if preset_params.get("birthday_years_back") else end


def birthday_anchor(
    immich_birth_date: date | None,
    override: date | None,
    *,
    person_name: str,
) -> date:
    """The event a birthday memory is anchored on, and where it came from.

    Immich is the source of truth: a birth date curated on the person is what
    every surface reads, so filling one in has a visible payoff. A date given
    for one run — ``--birthday MM-DD``, the wizard's picker — is an override
    and wins, because the only reason to type one is that the stored value is
    absent or wrong.

    With neither, this refuses rather than inventing an anchor, and the message
    says where to put one: a memory quietly rendered off a guessed date is
    worse than a memory that did not render.
    """
    chosen = override if override is not None else immich_birth_date
    if chosen is None:
        raise ValueError(
            f"{person_name} has no birth date, so there is no birthday to anchor the "
            f"memory on. Set one in Immich — People → {person_name} → edit → birth "
            "date — and every birthday memory will follow it from then on."
        )
    return date(chosen.year, chosen.month, chosen.day)


def _last_occurrence(birthday: date, reference: date) -> date:
    """The birthday on or before ``reference`` — today's counts as celebrated."""
    this_year = same_day_in_year(birthday, reference.year)
    if this_year <= reference:
        return this_year
    return same_day_in_year(birthday, reference.year - 1)


def _subtract_one_day(d: date) -> date:
    """Subtract one day from a date."""
    return date.fromordinal(d.toordinal() - 1)


def _add_one_day(d: date) -> date:
    """Add one day to a date."""
    return date.fromordinal(d.toordinal() + 1)


def build_trip(start: date, end: date) -> DateRange:
    """Build a DateRange for a trip from start to end date (inclusive).

    Args:
        start: Trip start date.
        end: Trip end date.

    Returns:
        DateRange covering the full trip.
    """
    return DateRange(
        start=datetime(start.year, start.month, start.day, 0, 0, 0),
        end=datetime(end.year, end.month, end.day, 23, 59, 59),
    )


def build_special_day(
    day: date,
    window: tuple[datetime, datetime] | None,
    run: tuple[datetime, datetime] | None = None,
) -> DateRange:
    """The scope of one day the library says something happened on.

    Three scopes, narrowest first.

    A recorded window *is* the scope, not a hint at it. The catalogue only
    records one when trimming to it removes a meaningful slice of the day, which
    is what says "the memory starts at the circuit, not at the cat on the
    balcony that morning" — so anything softer than using it as the bounds
    throws that judgement away. Its instants are passed through untouched,
    offset included, because they reach Immich's takenAfter/takenBefore as
    written and a window can legitimately end after midnight.

    Failing that, the run: the stretch of photographs the occasion actually
    left, which is what the scan grouped the day by in the first place. One
    catalogued day is a long occasion that ran most of two days, and scoping
    it to the date it began on stopped it at midnight with a quarter of its
    379 pictures on the other side.

    The calendar date is the last resort, for rows written before any run was
    recorded.

    **Shrink, don't pad.** If the window yields too few usable clips the memory
    gets shorter. It must never widen back to the run or to the whole day: that
    silently undoes the trim, and it is padding by another name. The run does
    not pad either — it never reaches beyond its own first and last picture, so
    a neighbouring day it merely shares a date with stays out.

    One range, never two. A day is one occasion, and the fetch list has no
    priority ordering to express "this window first, then the rest".
    """
    if window is not None:
        return DateRange(start=window[0], end=window[1])
    if run is not None:
        return DateRange(start=run[0], end=run[1])
    return DateRange(
        start=datetime(day.year, day.month, day.day, 0, 0, 0),
        end=datetime(day.year, day.month, day.day, 23, 59, 59),
    )


# Fixed-date holidays. Deliberately short: this is a starting set, and any date
# the list misses can be given as MM-DD.
_FIXED_HOLIDAYS = {
    "new_year": (1, 1),
    "valentines": (2, 14),
    "halloween": (10, 31),
    "christmas_eve": (12, 24),
    "christmas": (12, 25),
    "new_years_eve": (12, 31),
}


# Everything resolve_holiday answers to. Add a holiday to _FIXED_HOLIDAYS or a
# branch below and name it here, and every caller that asks "which dates are
# already a holiday memory" picks it up without being edited.
KNOWN_HOLIDAYS = (*_FIXED_HOLIDAYS, "easter", "thanksgiving", "mothers_day", "fathers_day")
# The ones whose date does not depend on the country.
WORLDWIDE_HOLIDAYS = (*_FIXED_HOLIDAYS, "easter")


def _easter(year: int) -> date:
    """Western Easter Sunday, by the anonymous Gregorian algorithm.

    Computed rather than tabulated: a table of Easter dates is wrong the year
    after it is written, and this is the holiday most likely to be photographed
    by families with young children.
    """
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    length = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * length) // 451
    month = (h + length - 7 * m + 114) // 31
    day = ((h + length - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _nth_weekday(year: int, month: int, weekday: int, nth: int) -> date:
    """The nth given weekday of a month, e.g. the fourth Thursday of November."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return date(year, month, 1 + offset + 7 * (nth - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    """The last given weekday of a month."""
    last = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


_SUNDAY = 6


def _french_mothers_day(year: int) -> date:
    """The last Sunday of May, moved a week on when Pentecost takes it."""
    last = _last_weekday(year, 5, _SUNDAY)
    return last + timedelta(weeks=1) if last == _easter(year) + timedelta(days=49) else last


# The family holidays that move by country, as ISO 3166 codes. A country not named keeps the
# first rule; a holiday a country does not keep at all is simply absent from its table.
_MOTHERS_DAY: dict[str, Callable[[int], date]] = {
    "": lambda y: _nth_weekday(y, 5, weekday=_SUNDAY, nth=2),
    "FR": _french_mothers_day,
    "GB": lambda y: _easter(y) - timedelta(days=21),
    "IE": lambda y: _easter(y) - timedelta(days=21),
    "ES": lambda y: _nth_weekday(y, 5, weekday=_SUNDAY, nth=1),
    "PT": lambda y: _nth_weekday(y, 5, weekday=_SUNDAY, nth=1),
    "MX": lambda y: date(y, 5, 10),
}
_FATHERS_DAY: dict[str, Callable[[int], date]] = {
    "": lambda y: _nth_weekday(y, 6, weekday=_SUNDAY, nth=3),
    "BE": lambda y: _nth_weekday(y, 6, weekday=_SUNDAY, nth=2),
    "AT": lambda y: _nth_weekday(y, 6, weekday=_SUNDAY, nth=2),
    "DE": lambda y: _easter(y) + timedelta(days=39),
    "IT": lambda y: date(y, 3, 19),
    "ES": lambda y: date(y, 3, 19),
    "PT": lambda y: date(y, 3, 19),
    "AU": lambda y: _nth_weekday(y, 9, weekday=_SUNDAY, nth=1),
    "NZ": lambda y: _nth_weekday(y, 9, weekday=_SUNDAY, nth=1),
}
_BY_COUNTRY = {
    "mothers_day": _MOTHERS_DAY,
    "fathers_day": _FATHERS_DAY,
}

# The few family days no public calendar lists, added on top of the country's public holidays.
_FAMILY_DAYS = (
    "valentines",
    "mothers_day",
    "fathers_day",
    "halloween",
    "christmas_eve",
    "new_years_eve",
)
_NAMES = {
    "new_year": "New Year's Day",
    "valentines": "Valentine's Day",
    "halloween": "Halloween",
    "christmas_eve": "Christmas Eve",
    "christmas": "Christmas",
    "new_years_eve": "New Year's Eve",
    "easter": "Easter",
    "thanksgiving": "Thanksgiving",
    "mothers_day": "Mother's Day",
    "fathers_day": "Father's Day",
}


def holiday_name(key: str) -> str:
    """How a holiday is written for a reader: its name, or the MM-DD it was given as."""
    return _NAMES.get(key, key)


def holidays_of(year: int, country: str) -> dict[date, str]:
    """Every holiday a family in ``country`` may keep in ``year``, each with its name.

    The country's public holidays come from the ``holidays`` library, which keeps some 250
    countries' calendars; on top of them, the few family days no public calendar lists.
    """
    days = _public_holidays(year, country)
    for key in _FAMILY_DAYS:
        days.setdefault(resolve_holiday(key, year, country=country), holiday_name(key))
    return days


def _public_holidays(year: int, country: str) -> dict[date, str]:
    import holidays as calendars

    try:
        kept = calendars.country_holidays(country.strip().upper(), years=year)
    except NotImplementedError:
        return {}
    if "en_US" in kept.supported_languages:
        kept = calendars.country_holidays(country.strip().upper(), years=year, language="en_US")
    return dict(kept.items())


def public_holiday_name(
    holiday: str, year: int, country: str, locale: str, *, spoken_only: bool = False
) -> str | None:
    """The calendar's own name for one of ``country``'s public holidays, in ``locale``'s language.

    None when ``holiday`` is not one of the country's public holidays. A calendar that does not
    speak the language names it in English, or in its own language when it has no English;
    with ``spoken_only``, it names nothing instead.
    """
    import holidays as calendars

    code = country.strip().upper()
    day = _public_named(_key(holiday), year, code)
    if day is None:
        return None
    try:
        calendar_of = calendars.country_holidays(code, years=year)
    except NotImplementedError:
        return None
    language = _calendar_language(locale, calendar_of.supported_languages)
    if spoken_only and (language or "").split("_")[0] != locale.replace("-", "_").split("_")[0]:
        return None
    if language is not None:
        calendar_of = calendars.country_holidays(code, years=year, language=language)
    names = str(calendar_of.get(day) or "").split("; ")
    english = _public_holidays(year, code).get(day, "").split("; ")
    # Two holidays on one date: the name in the same place as the one asked for.
    index = next(
        (
            i
            for i, name in enumerate(english)
            if _key(holiday) in (_key(name), _key(name).removesuffix("_day"))
        ),
        0,
    )
    return names[index] if index < len(names) and names[index] else None


def _calendar_language(locale: str, supported: tuple[str, ...]) -> str | None:
    """The calendar language closest to a film locale: exact, then the same language, then English."""
    wanted = locale.replace("-", "_")
    for choice in (
        wanted,
        *(code for code in supported if code.split("_")[0] == wanted.split("_")[0]),
        "en_US",
        "en_GB",
    ):
        if choice in supported:
            return choice
    return None


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


def _public_named(key: str, year: int, country: str) -> date | None:
    for day, name in _public_holidays(year, country).items():
        written = _key(name)
        if key in (written, written.removesuffix("_day")):
            return day
    return None


def _kept_in(key: str, year: int, country: str) -> date:
    rules = _BY_COUNTRY[key]
    rule = rules.get(country) or rules.get("")
    if rule is None:
        raise ValueError(f"{key} is not kept in {country}")
    return rule(year)


def known_holiday_key(holiday: str) -> str:
    """The key a holiday is known by ("christmas"), however it was written ("Christmas")."""
    key = holiday.strip().lower().replace("-", "_").replace(" ", "_")
    return next((known for known, name in _NAMES.items() if _key(name) == _key(holiday)), key)


def resolve_holiday(holiday: str, year: int, *, country: str = "US") -> date:
    """The date a holiday falls on in a given year, as ``country`` keeps it.

    Accepts a known name, the name of one of the country's public holidays (from the
    ``holidays`` library, e.g. "ascension day"), or an explicit ``MM-DD``. Moving holidays are
    computed, so they stay correct in years nobody has thought about yet. Mother's Day and
    Father's Day move by country; a holiday the country does not keep raises ``ValueError``.
    """
    # A known holiday named the way `holidays_of` writes it ("Valentine's Day") is that holiday.
    key = known_holiday_key(holiday)
    if key in _FIXED_HOLIDAYS:
        month, day = _FIXED_HOLIDAYS[key]
        return date(year, month, day)
    if key == "easter":
        return _easter(year)
    if key in _BY_COUNTRY:
        return _kept_in(key, year, country.strip().upper())
    # The calendar's own names carry punctuation ("All Saints' Day"): compare them the way
    # `_public_named` writes them.
    if (public := _public_named(_key(holiday), year, country)) is not None:
        return public

    try:
        month_str, day_str = holiday.strip().split("-")
        # A leap day is kept on 28 February in the other years, as a birthday is.
        return same_day_in_year(date(2000, int(month_str), int(day_str)), year)
    except (ValueError, TypeError) as exc:
        known = ", ".join(sorted(KNOWN_HOLIDAYS))
        raise ValueError(
            f"{holiday!r} is not kept in {country}. Use one of: {known}, one of the country's "
            "public holidays, or a MM-DD date."
        ) from exc


# How far back a holiday film reads when nobody says: every year a library can hold, the same
# reach On This Day has. A year with no picture costs one empty read and adds nothing to the film.
HOLIDAY_REACH_YEARS = 30
# The days either side of a holiday its film reads, every year.
HOLIDAY_WINDOW_DAYS = 2


def build_holiday(
    holiday: str,
    year: int,
    years_back: int | None = None,
    window_days: int = HOLIDAY_WINDOW_DAYS,
    today: date | None = None,
    country: str = "US",
) -> list[DateRange]:
    """One window per year around a holiday, most recent first, as ``country`` keeps it.

    A holiday is the date a library is most likely to have every single year, so
    it spans every year the library can hold (``HOLIDAY_REACH_YEARS``) unless
    ``years_back`` names fewer. ``years_back=N`` is the holiday of ``year`` and the N
    before it, the span a birthdays film gets and the N earlier years On This Day reads;
    ``0`` is that one holiday alone.

    ``today`` only affects the starting year, and only when it makes the first
    window impossible: asking for Christmas in August would otherwise include a
    Christmas that has not happened, spending one of the requested years on a
    window no photo can fall in. An explicit ``year`` from the caller is a
    choice and is left alone.
    """
    if years_back is not None and years_back < 0:
        return []
    reach = HOLIDAY_REACH_YEARS if years_back is None else years_back + 1

    if today is not None and resolve_holiday(holiday, year, country=country) > today:
        year -= 1

    ranges: list[DateRange] = []
    for offset in range(reach):
        centre = resolve_holiday(holiday, year - offset, country=country)
        start = centre - timedelta(days=window_days)
        end = centre + timedelta(days=window_days)
        ranges.append(
            DateRange(
                start=datetime(start.year, start.month, start.day, 0, 0, 0),
                end=datetime(end.year, end.month, end.day, 23, 59, 59),
            )
        )
    return ranges


def holiday_of_window(start: date, end: date, *, country: str = "US") -> str | None:
    """The holiday a holiday film's span was built around (`build_holiday` read backwards).

    A holiday film keeps one span, from its first year's window to its last; each window is
    the holiday and the days either side, so the span's first and last days give the
    holiday's date in those two years. A known holiday, then one of the country's public
    holidays, then a household's own fixed date (``MM-DD``); None when nothing falls there.
    """
    first = start + timedelta(days=HOLIDAY_WINDOW_DAYS)
    last = end - timedelta(days=HOLIDAY_WINDOW_DAYS)
    if first > last:
        return None

    def falls_there(holiday: str) -> bool:
        try:
            return (
                resolve_holiday(holiday, first.year, country=country) == first
                and resolve_holiday(holiday, last.year, country=country) == last
            )
        except ValueError:
            return False

    if found := next((known for known in KNOWN_HOLIDAYS if falls_there(known)), None):
        return found
    public = _public_holidays(last.year, country).get(last, "").split("; ")[0]
    if public and falls_there(public):
        return public
    return f"{last:%m-%d}" if (first.month, first.day) == (last.month, last.day) else None
