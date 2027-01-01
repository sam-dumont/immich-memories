"""Name a film from its own evidence.

The owner may type either line. A proven event outranks an old catalogue guess. The
reader may translate an existing card, but it never writes a fresh one. Otherwise
each type of film keeps the name the app gives it.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from datetime import date

    from immich_memories.analysis.events.recording import Recording
    from immich_memories.analysis.special_days.occasion import Occasion
    from immich_memories.config.loader import Config
    from immich_memories.processing.render_inputs import CutTitles
    from immich_memories.timeperiod import DateRange
    from immich_memories.titles.film_stories import FilmStories
    from immich_memories.titles.film_subtitle import SubtitleJudge

from immich_memories.analysis.events.words import town_in
from immich_memories.i18n import elide_french, film_text, resolve_film_locale, written_day
from immich_memories.titles.title_routing import PEOPLE_MEMORY_TYPES
from immich_memories.titles.title_source import TitleSource, override_source

logger = logging.getLogger(__name__)

__all__ = [
    "film_hemisphere",
    "has_an_event_title",
    "holiday_title",
    "resolve_film_title",
    "special_day_title",
    "static_title",
    "template_title",
    "years_spanned",
]


def film_hemisphere(
    config: Config, memory_type: str | None, preset_params: dict | None
) -> str | None:
    """The hemisphere that names this film's season: the one its window was built for.

    A season run carries the hemisphere its dates came from; anything else reads the
    home base. Without it a summer is titled by its months.
    """
    if memory_type == "season" and (hemisphere := (preset_params or {}).get("hemisphere")):
        return str(hemisphere)
    return config.trips.hemisphere


def _title_override_result(
    title_override: str | None,
    subtitle_override: str | None,
    *,
    memory_type: str | None,
    memory_preset_params: dict | None,
    locale: str,
    privacy_mode: bool,
) -> tuple[str, str | None, TitleSource] | None:
    """The (title, subtitle, source) to return for ``title_override``, or ``None``.

    A special day's catalogue title is written in the install's language, and the row records
    which (#2667); a row with no language is from an older scan, which wrote English (#1959). A
    row already in the film's language is its title. In another language it is ``None``: the
    caller may ask for a translation without any other facts from the pictures. A birth
    or a birthday never gets here: the app names it (`_named_by_the_app`).
    """
    if not title_override:
        return None
    params = memory_preset_params or {}
    source = override_source(title_override, memory_type, params)
    written_in = params.get("title_locale") or "en"
    if source is TitleSource.OCCASION and memory_type == "special_day":
        if written_in != locale:
            return None
        if privacy_mode and (params.get("occasion") or {}).get("kind") == "outing":
            return None
        # The scan had only a date. The selected pictures and recording can now name it.
        if params.get("day") and title_override == written_day(
            params["day"], written_in, year=True
        ):
            return None
    return title_override, subtitle_override, source


def _named_by_the_app(
    title_override: str | None,
    subtitle_override: str | None,
    *,
    memory_type: str | None,
    memory_preset_params: dict | None,
    locale: str,
    first_names: bool,
) -> tuple[str, str | None, TitleSource] | None:
    """A special day that was a birth or a birthday, titled by the app in the film's language.

    The row's title stands when it was written for its occasion in the film's language, a
    hand edit included. The app names the day instead when the row is in another language,
    or when its occasion was read from the day's pictures (`occasion.with_its_occasion`): an
    older scan's English title, or a day with no row, is then titled as a fresh scan would
    title it. A title somebody typed always wins, and the catalogue's subtitle goes with
    the catalogue's title.
    """
    if memory_type != "special_day":
        return None
    params = memory_preset_params or {}
    from immich_memories.analysis.special_days.occasion import (
        NAMED_BY_THE_APP,
        OCCASION_FROM_PICTURES,
        Occasion,
    )

    if title_override and (
        override_source(title_override, memory_type, params) is not TitleSource.OCCASION
        or (not params.get(OCCASION_FROM_PICTURES) and params.get("title_locale") == locale)
    ):
        return None
    occasion = Occasion.from_record(params.get("occasion"))
    if occasion is None or occasion.kind not in NAMED_BY_THE_APP:
        return None
    title = occasion_title(occasion, locale=locale, first_names=first_names)
    if not title:
        return None
    subtitle = None if subtitle_override == params.get("subtitle") else subtitle_override
    return title, subtitle, TitleSource.OCCASION


def _hide_catalogue_subtitle(
    subtitle: str | None, memory_type: str | None, params: dict | None, locale: str, private: bool
) -> bool:
    row = params or {}
    if memory_type != "special_day" or subtitle != row.get("subtitle"):
        return False
    if private and (row.get("occasion") or {}).get("kind") == "outing":
        return True
    return (row.get("title_locale") or "en") != locale


def _trip_place_title(memory_type: str | None, params: dict | None, locale: str) -> str | None:
    """A trip's title from where it went and when, as its title card sets it; else None."""
    if memory_type != "trip":
        return None
    from immich_memories.generate_privacy import generate_trip_title_text

    return generate_trip_title_text(params or {}, locale)


def _pictured_holiday(
    config: Config, day: date, locale: str, clips: Sequence[Any], stories: FilmStories | None
) -> str | None:
    from immich_memories.memory_types.holiday_params import holiday_name_on

    evidence = [text for clip in clips if (text := getattr(clip, "llm_description", None))]
    if stories and stories.summary:
        evidence.append(stories.summary)
    if not evidence or not (holiday := holiday_name_on(day, config, locale)):
        return None
    # Captions may be in English even when the summary is in the film's language.
    for name in (holiday, holiday_name_on(day, config, "en")):
        if name and any(
            re.search(rf"(?<!\w){re.escape(name)}(?!\w)", line, re.IGNORECASE) for line in evidence
        ):
            return holiday
    return None


def special_day_title(
    config: Config,
    preset_params: dict | None,
    memory_type: str | None,
    start: Any,
    *,
    clips: Sequence[Any] = (),
    stories: FilmStories | None = None,
    saved: CutTitles | None = None,
) -> tuple[str, TitleSource] | None:
    """Name a day by a celebration shown in the cut, its place and date, or just its date."""
    day = (preset_params or {}).get("day") or start
    if memory_type != "special_day" or day is None:
        return None
    day = day.date() if isinstance(day, datetime) else day
    locale = resolve_film_locale(config.title_screens.locale)
    if holiday := _pictured_holiday(config, day, locale, clips, stories):
        return f"{holiday} · {day.year}", TitleSource.OCCASION
    return _day_place(clips, saved, stories, locale, day)


def occasion_title(occasion: Occasion, *, locale: str, first_names: bool = True) -> str:
    """A birth or a birthday named in ``locale``'s language; "" for an event.

    "Naissance de Kit", "Anniversaire de Kit": the occasion and the people it is about, from the
    registry, never from a model, each by first name unless the install titles full names
    (`title_screens.use_first_name_only`, the person films' own rule).
    """
    from immich_memories.filename_builder import title_cast_names
    from immich_memories.i18n import spoken_list

    names = title_cast_names({"person_names": list(occasion.people)}, first_names)
    if occasion.kind == "birth":
        from immich_memories.analysis.special_days.title import birth_title

        return birth_title(names, locale)
    if occasion.kind == "birthday":
        return birthday_words(spoken_list(names, locale), locale)
    return ""


def _title_settings(config: Config) -> tuple[str, bool]:
    screen = config.title_screens
    return (
        (resolve_film_locale(screen.locale), screen.use_first_name_only)
        if screen
        else (resolve_film_locale("en"), True)
    )


def _translator(
    config: Config,
    enabled: bool | None,
    private: bool,
    reader: Callable[[], SubtitleJudge] | None,
) -> Callable[[], SubtitleJudge] | None:
    """Only non-private, opted-in films can send a catalogue card for translation."""
    if private or enabled is False or (enabled is None and not config.title_screens.llm_titles):
        return None
    if config.llm.enabled and config.llm.model:
        return reader
    if enabled:
        logger.warning("--llm-title needs a configured LLM; using the template title")
    return None


def has_an_event_title(memory_type: str | None) -> bool:
    """Whether a film of this type may be named after its event: not one of a period or people,
    and not a trip or an album, which have names of their own."""
    from immich_memories.titles.title_routing import STATIC_TITLE_MEMORY_TYPES

    return memory_type not in STATIC_TITLE_MEMORY_TYPES | {"trip", "album"}


def _titled_by_its_event(
    event: Callable[[], str | None] | None,
    title_override: str | None,
    subtitle_override: str | None,
    *,
    memory_type: str | None,
    memory_preset_params: dict | None,
) -> tuple[str, str | None, TitleSource] | None:
    """The race or festival a one-outing film shows, by its own name; else None.

    A name somebody typed stands. The catalogue's title does not: a model wrote it from the
    pictures' captions, and the event's name was read on its signs.
    """
    params = memory_preset_params or {}
    typed = title_override and (
        override_source(title_override, memory_type, params) is not TitleSource.OCCASION
    )
    if event is None or typed or not has_an_event_title(memory_type):
        return None
    if not (title := event()):
        return None
    subtitle = None if subtitle_override == params.get("subtitle") else subtitle_override
    return title, subtitle, TitleSource.EVENT


def _outing_place(clips: list[Any], recording: Recording | None, locale: str = "en") -> str | None:
    """Follow the outing's clock, even when the edit opens on a later picture."""
    from immich_memories.analysis.special_days.detection import capture_clock

    photos = [asset for clip in clips if (asset := getattr(clip, "asset", None)) is not None]
    photos.sort(key=capture_clock)
    if recording and recording.places:
        return town_in(recording.places[-1][0], locale)
    if recording:
        photos = list(recording.endpoints(photos))
    if not photos:
        return None
    for exif in (photos[-1].exif_info, photos[0].exif_info):
        if exif and (town := exif.city or exif.place_name):
            return town_in(town, locale, getattr(exif, "country", None))
    return None


def _outing_title(
    memory_type: str | None,
    params: dict | None,
    locale: str,
    clips: list[Any],
    recording: Recording | None,
) -> str | None:
    """Name an outing from the recording and its finish or start."""
    if memory_type != "special_day" or not params or not params.get("day"):
        return None
    if recording:
        from immich_memories.analysis.events.venues import recorded_title

        if site := recorded_title(recording, locale):
            return site
    if (params.get("occasion") or {}).get("kind") != "outing":
        return None
    place = _outing_place(clips, recording, locale)
    activity = params.get("outing_activity")
    if not activity and not place:
        return written_day(params["day"], locale, year=True)
    if activity not in {"ride", "run", "walk", "hike", "ski"}:
        activity = "other"
    label = film_text(f"outing.{activity}", locale)
    where_or_when = place or written_day(params["day"], locale, year=True)
    return f"{label} · {where_or_when}"


def _years_in(clips: list[Any]) -> set[int]:
    """The years the selected pictures were taken in, as the film's dates read them."""
    taken = (getattr(getattr(c, "asset", None), "local_taken_at", None) for c in clips)
    return {day.year for day in taken if day is not None}


def _titled_by_its_kind(
    *,
    config: Config,
    memory_type: str,
    date_range: DateRange,
    person_names: list[str],
    preset_params: dict | None,
    clips: list[Any],
    subtitle_override: str | None,
    saved: CutTitles | None,
    stories: FilmStories | None,
    locale: str,
) -> tuple[str, str | None, TitleSource]:
    """The film's own title, with a typed or still-representative subtitle."""
    from immich_memories.titles.film_subtitle import checked_period_subtitle

    title = static_title(
        config,
        memory_type=memory_type,
        date_range=date_range,
        person_name=person_names[0] if person_names else None,
        preset_params=preset_params,
        years=_years_in(clips),
    )
    source = TitleSource.OCCASION if memory_type == "holiday" else TitleSource.FALLBACK
    if not subtitle_override and saved and saved.title == title and stories:
        subtitle_override = checked_period_subtitle(
            saved.subtitle,
            title=title,
            thesis=stories.thesis or "",
            places=stories.places,
            locale=locale,
            summary=stories.summary,
            stories=stories.stories,
            memory_type=memory_type,
        )
    return title, subtitle_override, source


def _without_model(
    own: tuple[str, TitleSource] | None, subtitle: str | None
) -> tuple[str | None, str | None, TitleSource | None]:
    return (own[0], subtitle, own[1]) if own else (None, subtitle, None)


def _owner_card(
    saved: CutTitles | None, title: str | None, subtitle: str | None, params: dict | None
) -> tuple[str, str | None, TitleSource] | None:
    """Only a newer edit takes precedence over the owner's saved heading."""
    if not saved or not saved.title or saved.source != TitleSource.OVERRIDE:
        return None
    row = params or {}
    if title and title != row.get("title"):
        return None
    caption = subtitle if subtitle and subtitle != row.get("subtitle") else saved.subtitle
    return saved.title, caption, TitleSource.OVERRIDE


def _review_trip(
    saved: CutTitles | None,
    params: dict | None,
    dates: DateRange,
    stories: FilmStories | None,
    locale: str,
    subtitle: str | None,
) -> tuple[str, str | None, TitleSource] | None:
    """Keep the original trip card when it still names the trip being reviewed."""
    from immich_memories.titles.film_subtitle import stock_line, trip_caption
    from immich_memories.titles.llm_titles import memory_title_facts
    from immich_memories.titles.title_guards import names_the_place, refusing_a_wrong_year
    from immich_memories.titles.title_suggestion import TitleSuggestion

    if not saved or saved.source != TitleSource.MODEL or not saved.title or not params:
        return None
    keys = ("location_name", "trip_start", "trip_end")
    if any(not params.get(k) or params[k] != saved.preset_params.get(k) for k in keys):
        return None
    title = saved.title
    place = memory_title_facts(params).place
    if not place or stock_line(title, locale) or not names_the_place(title, place, locale):
        return None
    if not refusing_a_wrong_year(
        TitleSuggestion(title), str(dates.start.date()), str(dates.end.date())
    ):
        return None
    return (
        title,
        subtitle or trip_caption(saved.subtitle, title, stories, locale),
        TitleSource.MODEL,
    )


def _day_towns(clips: Sequence[Any], locale: str) -> list[str]:
    """A geocoder may fill a gap, never move the day."""
    exifs = [getattr(getattr(c, "asset", None), "exif_info", None) for c in clips]
    known = [e for e in exifs if e and e.city] or [e for e in exifs if e and e.place_name]
    places = (town_in(e.city or e.place_name, locale, getattr(e, "country", None)) for e in known)
    return list(dict.fromkeys(places))


def _day_place(
    clips: Sequence[Any],
    saved: CutTitles | None,
    stories: FilmStories | None,
    locale: str,
    day: date,
) -> tuple[str, TitleSource]:
    from immich_memories.i18n import month_name_forms
    from immich_memories.titles.film_subtitle import describes_day

    date_label = written_day(day, locale, year=True)
    towns = _day_towns(clips, locale)
    if not towns:
        return date_label, TitleSource.FALLBACK
    title = ""
    if saved and saved.source == TitleSource.MODEL and saved.preset_params.get("day") == day:
        title = saved.title or ""
    # More pictures may have been taken at home than at the destination.
    named = [
        town
        for town in towns
        if re.search(rf"(?<![\w-]){re.escape(town)}(?![\w-])", title, re.IGNORECASE)
    ]
    if (
        len(named) > 1
        and title == f"{', '.join(sorted(named, key=title.find))} {day.year}"
        and set(named) == set(towns)
    ):
        return title, TitleSource.MODEL
    place = named[0] if named else towns[0]
    if named and describes_day(title, place, stories, locale):
        return title, TitleSource.MODEL
    if title and len(towns) == 1 and stories and stories.places == (place,):
        month = film_text(
            "title.month_year", locale, year=day.year, **month_name_forms(day.month, locale)
        )
        if title in {f"{place}, {when}" for when in (day.year, month, date_label)}:
            return title, TitleSource.MODEL
    return f"{place}, {date_label}", TitleSource.PLACE


def resolve_film_title(
    *,
    enabled: bool | None,
    title_override: str | None,
    subtitle_override: str | None = None,
    clips: list[Any],
    config: Config,
    memory_type: str | None,
    date_range: DateRange,
    person_names: list[str],
    memory_preset_params: dict | None = None,
    album_lookup: Callable[[], str | None] | None = None,
    stories: FilmStories | None = None,
    ask: Callable[..., Any] | None = None,
    subtitle_reader: Callable[[], SubtitleJudge] | None = None,
    event: Callable[[], str | None] | None = None,
    recording: Recording | None = None,
    privacy_mode: bool = False,
    saved_card: CutTitles | None = None,
) -> tuple[str | None, str | None, TitleSource | None]:
    """Resolve the card once for every surface, including reviews of a saved cut.

    A typed line always wins. The app supplies period, person and calendar titles.
    A verified event or the catalogue can name a special day. With model titles
    enabled, the reader may translate a foreign catalogue entry. Without a title,
    trips keep their place and special days use their own pictures and date.
    The older free-writing hooks `ask` and `album_lookup` remain accepted for callers.
    """
    del ask, album_lookup
    locale, first_names = _title_settings(config)

    if privacy_mode:
        saved_card = None
    if owner := _owner_card(saved_card, title_override, subtitle_override, memory_preset_params):
        return owner
    if named := _named_by_the_app(
        title_override,
        subtitle_override,
        memory_type=memory_type,
        memory_preset_params=memory_preset_params,
        locale=locale,
        first_names=first_names,
    ):
        return named

    if at_an_event := _titled_by_its_event(
        None if privacy_mode else event,
        title_override,
        subtitle_override,
        memory_type=memory_type,
        memory_preset_params=memory_preset_params,
    ):
        return at_an_event

    if _hide_catalogue_subtitle(
        subtitle_override, memory_type, memory_preset_params, locale, privacy_mode
    ):
        subtitle_override = None

    if override := _title_override_result(
        title_override,
        subtitle_override,
        memory_type=memory_type,
        memory_preset_params=memory_preset_params,
        locale=locale,
        privacy_mode=privacy_mode,
    ):
        return override

    from immich_memories.titles.title_routing import STATIC_TITLE_MEMORY_TYPES

    if memory_type in STATIC_TITLE_MEMORY_TYPES:
        return _titled_by_its_kind(
            config=config,
            memory_type=memory_type,
            date_range=date_range,
            person_names=person_names,
            preset_params=memory_preset_params,
            clips=clips,
            subtitle_override=subtitle_override,
            saved=saved_card,
            stories=stories,
            locale=locale,
        )

    if memory_type == "trip" and (
        trip := _review_trip(
            saved_card, memory_preset_params, date_range, stories, locale, subtitle_override
        )
    ):
        return trip

    if privacy_mode:
        clips, stories, recording = [], None, None
    if outing := _outing_title(memory_type, memory_preset_params, locale, clips, recording):
        return outing, subtitle_override, TitleSource.OCCASION

    own = special_day_title(
        config,
        memory_preset_params,
        memory_type,
        date_range.start,
        clips=clips,
        stories=stories,
        saved=saved_card,
    )
    if place := _trip_place_title(memory_type, memory_preset_params, locale):
        own = place, TitleSource.PLACE
    from immich_memories.titles.catalogue_translation import translated_card

    if card := translated_card(
        memory_type=memory_type,
        params=memory_preset_params,
        locale=locale,
        reader=_translator(config, enabled, privacy_mode, subtitle_reader),
        stories=stories,
        people=person_names,
    ):
        return card.title, subtitle_override or card.subtitle, TitleSource.MODEL

    return _without_model(own, subtitle_override)


def holiday_title(
    preset_params: dict,
    memory_type: str | None,
    end: Any,
    locale: str,
    years: Collection[int] = (),
) -> tuple[str, None] | None:
    """A holiday film's title: the holiday's own name and the years the cut shows, or None.

    "Assomption · 2004–2026": the name in the film's language, then the span of the years
    with footage, the first to the last (owner ruling: a list of every run of years was too
    much). Never a season label, and never a year with no footage at either end, so the years
    come from the cut (`years`); before there is a cut, the name stands alone. No fallback occasion: a holiday that arrives without its parameter keeps the
    template's own title rather than claiming to be somebody's Christmas.
    """
    holiday = preset_params.get("holiday")
    if memory_type != "holiday" or not end or not holiday:
        return None
    from immich_memories.memory_types.factory import holiday_label

    name = holiday_label(
        holiday,
        end.year,
        locale,
        country=preset_params.get("country") or "US",
        own_name=preset_params.get("holiday_name"),
    )
    return (f"{name} · {years_spanned(years)}" if years else name), None


def years_spanned(years: Collection[int]) -> str:
    """Years as a title writes them: the first to the last ("2004–2026"), one year alone."""
    first, last = min(years), max(years)
    return str(first) if first == last else f"{first}\u2013{last}"


def dateless_people_title(
    preset_params: dict,
    memory_type: str | None,
    person_name: str | None,
    years: Collection[int] = (),
) -> tuple[str, str | None] | None:
    """A people film nobody dated: the years its cut shows, under the people's names.

    With no dates typed, the window opens at a birth date ("January 1988 to October 2026")
    so no matching picture is missed, but the pictures often start years later. The title
    names the years the film shows ("Kit · 2003–2026"), the span a holiday film uses. A
    film with typed dates keeps the dates asked for; before there is a cut, this is None.
    """
    if memory_type not in PEOPLE_MEMORY_TYPES or not years:
        return None
    if not preset_params.get("window_origin") or preset_params.get("birthday"):
        return None
    return years_spanned(years), person_name


def birthday_title(
    preset_params: dict,
    memory_type: str | None,
    end: Any,
    person_name: str | None,
    locale: str,
    years: Collection[int] = (),
) -> tuple[str, str | None] | None:
    """Name the birthday being celebrated, or the years a birthdays film shows.

    The year of the birthday over whose birthday it is ("2026", "Anniversaire de Kit"): a
    birthday film titled with the person's name alone never said what it celebrated. A
    birthdays film (``birthday_years_back``) gets the span of the years its cut shows, as a
    holiday does ("2021–2026"); before there is a cut, the celebrated year.
    """
    if memory_type != "person_spotlight" or not preset_params.get("birthday") or end is None:
        return None
    from immich_memories.memory_types.date_builders import celebrated_day

    spanned = preset_params.get("birthday_years_back") and years
    when = years_spanned(years) if spanned else str(celebrated_day(end, preset_params).year)
    if not person_name:
        return when, None
    return when, birthday_words(person_name, locale)


def birthday_words(person_name: str, locale: str) -> str:
    """ "Kit's birthday", "Anniversaire d'Anne", in the film's language."""
    named = film_text("story.birthday", locale, name=person_name)
    return elide_french(named) if locale == "fr" else named


def static_title(
    config: Config,
    *,
    memory_type: str,
    date_range: DateRange,
    person_name: str | None,
    preset_params: dict | None = None,
    years: Collection[int] = (),
) -> str:
    """A typed film's title as the app writes it: who or what, then when.

    "Kit's birthday · 2026", "Kit & Pat · 2025", "Summer 2025", "Christmas · 2019–2025": the
    template's two lines on one, the person or occasion first. A day across the years gets the
    span of the years its cut shows, as a holiday does, in place of a line saying it spans
    years.
    """
    main, beneath = template_title(
        config,
        memory_type=memory_type,
        date_range=date_range,
        person_name=person_name,
        preset_params=preset_params,
        years=years,
    )
    if memory_type == "on_this_day":
        beneath = None
        if years:
            main = f"{main} · {years_spanned(years)}"
    return " · ".join(dict.fromkeys(part for part in (beneath, main) if part))


def template_title(
    config: Config,
    *,
    memory_type: str | None,
    date_range: DateRange,
    person_name: str | None,
    preset_params: dict | None = None,
    years: Collection[int] = (),
) -> tuple[str, str | None]:
    """The title and subtitle the render's template layers write when nothing names the film.

    The same inputs the title screen reads, so a plan that stops before rendering can say
    what the film opens on instead of "from the template" (#2153). ``years`` are the years
    the cut shows, which a holiday's title names.
    """
    from immich_memories.filename_builder import build_title_person_name
    from immich_memories.generate_privacy import generate_trip_title_text
    from immich_memories.titles.text_builder import generate_title, infer_selection_type

    params = preset_params or {}
    locale = resolve_film_locale(config.title_screens.locale)
    if occasion := holiday_title(params, memory_type, date_range.end, locale, years):
        return occasion
    if memory_type == "trip" and (trip := generate_trip_title_text(params, locale)):
        return trip, None
    if day := special_day_title(config, params, memory_type, date_range.start):
        return day[0], None
    name = build_title_person_name(
        memory_type=memory_type,
        preset_params=params,
        person_name=person_name,
        use_first_name_only=config.title_screens.use_first_name_only,
        locale=locale,
    )
    if birthday := birthday_title(params, memory_type, date_range.end, name, locale, years):
        return birthday
    if people := dateless_people_title(params, memory_type, name, years):
        return people
    # Calendar days, not instants: a season is recognised by its first and last day.
    start, end = date_range.start.date(), date_range.end.date()
    selection = infer_selection_type(start_date=start, end_date=end, memory_type=memory_type)
    info = generate_title(
        selection,
        start_date=start,
        end_date=end,
        person_name=name,
        locale=locale,
        hemisphere=film_hemisphere(config, memory_type, params),
    )
    return info.main_title, info.subtitle or None
