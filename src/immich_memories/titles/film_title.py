"""Decide a film's title for any surface: an explicit title, the app's own, the model's.

A typed film (a period, a person, a birthday, a holiday, a day across the years) is
titled by what it is and when, as the app writes it: "Kit's birthday · 2026". No model
writes it: a model asked for a birthday's title put a day of the year before under the
birthday's year. Under it goes a typed subtitle, else, with model-written text on, a few
words the reader writes from the period thesis (`film_subtitle`), else nothing. A special
day opens on what the catalogue named it; a birth, a birthday or a holiday is named again by
the app in another language, and an event is reworded by the model, or titled by its holiday
or its date without one (`special_day_title`). Trips keep their own
prompt and their own opt-in, and `--no-llm-title` pins the template.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from immich_memories.analysis.special_days.occasion import Occasion
    from immich_memories.config.loader import Config
    from immich_memories.timeperiod import DateRange
    from immich_memories.titles.film_stories import FilmStories
    from immich_memories.titles.film_subtitle import SubtitleJudge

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


def _descriptions(clips: list[Any]) -> list[str]:
    """What the analyzer said about each selected clip, for the prompt."""
    return [d for c in clips if (d := getattr(c, "llm_description", None))]


def _ask_the_llm(**kwargs: Any) -> Any:
    from immich_memories.titles.llm_titles import generate_title_with_llm

    return asyncio.run(generate_title_with_llm(**kwargs))


def _album_of_the_cut(lookup: Callable[[], str | None] | None) -> str | None:
    """The album the cut mostly sits in, when the run can ask Immich for it."""
    if lookup is None:
        return None
    try:
        return lookup()
    except Exception:  # WHY: a title fact must not fail the whole run
        logger.debug("Album lookup failed; the title goes without it", exc_info=True)
        return None


def _places_by_day(clips: list[Any]) -> list[str]:
    """Where the cut's pictures were taken, one line per day: "2025-07-05: Ixelles, Belgium"."""
    from immich_memories.analysis.places.names import shown_city

    by_day: dict[str, dict[str, None]] = {}
    for clip in clips:
        if (asset := getattr(clip, "asset", None)) is None:
            continue
        exif = getattr(asset, "exif_info", None)
        place = ", ".join(
            part
            for part in (shown_city(exif), getattr(exif, "country", None) if exif else None)
            if part
        )
        if place:
            day = asset.local_taken_at.date().isoformat()
            by_day.setdefault(day, {})[place] = None
    return [f"{day}: {' / '.join(places)}" for day, places in sorted(by_day.items())]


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
    title_override: str,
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
    caller clears it and the model rewords it, with no one from the pictures to name. A birth
    or a birthday never gets here: the app names it (`_named_by_the_app`).
    """
    params = memory_preset_params or {}
    source = override_source(title_override, memory_type, params)
    written_in = params.get("title_locale") or "en"
    if source is TitleSource.OCCASION and memory_type == "special_day":
        if written_in != locale:
            return None
        # The scan had only a date. The selected pictures and recording can now name it.
        if (params.get("occasion") or {}).get("kind") == "outing" and (
            privacy_mode
            or (
                params.get("day")
                and title_override == written_day(params["day"], written_in, year=True)
            )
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


def special_day_title(
    config: Config, preset_params: dict | None, memory_type: str | None, start: Any
) -> tuple[str, TitleSource] | None:
    """What a special day is called when nothing better names it, and the title's source.

    A holiday is its own name and year ("Noël · 2021"), any other day its date ("24 juin
    2021"), in the film's language and with no model: never the month it fell in.
    """
    day = (preset_params or {}).get("day") or start
    if memory_type != "special_day" or day is None:
        return None
    from immich_memories.memory_types.holiday_params import holiday_name_on

    day = day.date() if isinstance(day, datetime) else day
    locale = resolve_film_locale(config.title_screens.locale)
    if holiday := holiday_name_on(day, config, locale):
        return f"{holiday} · {day.year}", TitleSource.OCCASION
    return written_day(day, locale, year=True), TitleSource.FALLBACK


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


def _towns_in(locations: list[str]) -> list[str]:
    return [
        place.partition(",")[0]
        for row in locations
        for place in row.partition(": ")[2].split(" / ")
    ]


def _title_settings(config: Config) -> tuple[str, bool]:
    screen = config.title_screens
    return (
        (resolve_film_locale(screen.locale), screen.use_first_name_only)
        if screen
        else (resolve_film_locale("en"), True)
    )


def _model_suggested_title(
    *,
    ask: Callable[..., Any],
    memory_type: str | None,
    config: Config,
    llm_config: Any,
    date_range: DateRange,
    person_names: list[str],
    clips: list[Any],
    memory_preset_params: dict | None,
    album_lookup: Callable[[], str | None] | None,
    subtitle_override: str | None,
    stories: FilmStories | None,
) -> tuple[str | None, str | None, TitleSource | None]:
    """Ask the reader for a title; any failure falls back to the template layers."""
    from dataclasses import replace

    from immich_memories.titles.film_subtitle import broken_name_list
    from immich_memories.titles.llm_titles import memory_title_facts

    display = (memory_preset_params or {}).get("person_display_names")
    if display is not None:
        person_names = [name for name in display.values() if name]
    facts = replace(memory_title_facts(memory_preset_params), stories=stories)
    if facts.album_name is None and memory_type != "album":
        facts = replace(facts, album_name=_album_of_the_cut(album_lookup))

    start, end = date_range.start.date(), date_range.end.date()
    # Resolved here, not left to the prompt builder: "auto" must never reach
    # the model, which would otherwise read it literally as "Language: Auto".
    locale, _ = _title_settings(config)
    try:
        locations = _places_by_day(clips)
        suggestion = ask(
            memory_type=memory_type or "year",
            locale=locale,
            start_date=str(start),
            end_date=str(end),
            duration_days=(end - start).days,
            daily_locations=locations or None,
            person_names=person_names or None,
            clip_descriptions=_descriptions(clips) or None,
            facts=facts,
            llm_config=llm_config,
        )
    except Exception:  # WHY: an optional title must not fail the whole run
        logger.warning("LLM title generation failed; using the template title", exc_info=True)
        return None, subtitle_override, None

    if not suggestion or not getattr(suggestion, "title", None):
        return None, subtitle_override, None
    title, subtitle = suggestion.title, getattr(suggestion, "subtitle", None)
    if broken_name_list(
        title, stories=stories, people=person_names, places=_towns_in(locations), locale=locale
    ):
        return None, subtitle_override, None
    if memory_type == "special_day":
        from immich_memories.titles.film_subtitle import checked_day_lines

        title, subtitle = checked_day_lines(
            title,
            subtitle,
            params=memory_preset_params or {},
            stories=stories,
            people=person_names,
            locale=locale,
        )
        if not title:
            return None, subtitle_override, None
    return title, subtitle_override or subtitle, TitleSource.MODEL


def _asks_the_model(
    *, enabled: bool | None, opted_in: bool, memory_type: str | None, configured: bool
) -> bool:
    """Whether this run should put the question to the reader at all.

    ``enabled`` is the run's own `--llm-title/--no-llm-title`; without one, model titles
    follow `title_screens.llm_titles` (``opted_in``), off by default while they are
    experimental. Opted in, a special day asks the model and a trip waits for the flag.
    """
    if enabled is False or (enabled is None and not opted_in):
        return False
    if not configured:
        if enabled:
            logger.warning("--llm-title needs a configured LLM; using the template title")
        return False
    if enabled:
        return True

    from immich_memories.titles.title_routing import OCCASION_MEMORY_TYPES, PEOPLE_MEMORY_TYPES

    return memory_type in PEOPLE_MEMORY_TYPES or memory_type in OCCASION_MEMORY_TYPES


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


def _outing_place(clips: list[Any]) -> str | None:
    """Follow the outing's clock, even when the edit opens on a later picture."""
    from immich_memories.analysis.places.names import shown_city
    from immich_memories.analysis.special_days.detection import capture_clock

    photos = [asset for clip in clips if (asset := getattr(clip, "asset", None)) is not None]
    if not photos:
        return None
    photos.sort(key=capture_clock)
    return shown_city(photos[-1].exif_info) or shown_city(photos[0].exif_info)


def _outing_title(
    memory_type: str | None, params: dict | None, locale: str, clips: list[Any]
) -> str | None:
    """Name an outing from the recording and its finish or start."""
    if memory_type != "special_day" or not params or not params.get("day"):
        return None
    if (params.get("occasion") or {}).get("kind") != "outing":
        return None
    place = _outing_place(clips)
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


def _subtitle_from_the_thesis(
    *,
    enabled: bool | None,
    config: Config,
    title: str,
    memory_type: str,
    stories: FilmStories | None,
    reader: Callable[[], SubtitleJudge] | None,
) -> str | None:
    """A few words the reader writes under a typed film's title, or None.

    Asked only with model-written text on (`title_screens.llm_titles`, the summary's opt-in,
    or `--llm-title` for one run), a reader configured, and a period thesis the run recorded;
    `--no-llm-title` asks nothing.
    """
    thesis = stories.thesis if stories is not None else None
    llm = config.llm
    opted_in = config.title_screens.llm_titles if enabled is None else enabled
    if not opted_in or not (llm.enabled and llm.model) or not thesis or reader is None:
        return None
    from immich_memories.titles.film_subtitle import read_subtitle

    try:
        return read_subtitle(
            reader(),
            title=title,
            thesis=thesis,
            stories=stories.stories if stories is not None else (),
            memory_type=memory_type,
            summary=stories.summary if stories is not None else None,
            places=stories.places if stories is not None else (),
            locale=resolve_film_locale(config.title_screens.locale),
        )
    except Exception:  # WHY: an optional subtitle must not fail the whole run
        logger.warning("The film's subtitle could not be written; the title stands alone")
        return None


def _titled_by_its_kind(
    *,
    enabled: bool | None,
    config: Config,
    memory_type: str,
    date_range: DateRange,
    person_names: list[str],
    preset_params: dict | None,
    clips: list[Any],
    subtitle_override: str | None,
    stories: FilmStories | None,
    subtitle_reader: Callable[[], SubtitleJudge] | None,
) -> tuple[str, str | None, TitleSource]:
    """A typed film's own title, under it a typed subtitle or the reader's few words."""
    title = static_title(
        config,
        memory_type=memory_type,
        date_range=date_range,
        person_name=person_names[0] if person_names else None,
        preset_params=preset_params,
        years=_years_in(clips),
    )
    source = TitleSource.OCCASION if memory_type == "holiday" else TitleSource.FALLBACK
    subtitle = subtitle_override or _subtitle_from_the_thesis(
        enabled=enabled,
        config=config,
        title=title,
        memory_type=memory_type,
        stories=stories,
        reader=subtitle_reader,
    )
    return title, subtitle, source


def _without_model(
    own: tuple[str, TitleSource] | None, subtitle: str | None
) -> tuple[str | None, str | None, TitleSource | None]:
    return (own[0], subtitle, own[1]) if own else (None, subtitle, None)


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
    ask: Callable[..., Any] = _ask_the_llm,
    subtitle_reader: Callable[[], SubtitleJudge] | None = None,
    event: Callable[[], str | None] | None = None,
    privacy_mode: bool = False,
) -> tuple[str | None, str | None, TitleSource | None]:
    """Return the (title, subtitle, source) the run should use.

    Owns the whole precedence so the caller gains no branches: an explicit
    title wins, then a typed film's own (`static_title`), then the model's, then a
    trip's place title or a special day's holiday or date, then the template
    (signalled by ``None``, with no source: the template layers name it later). The subtitle falls back to
    ``subtitle_override`` on every path. A trip's place title is returned, not
    left to the template, so the cut keeps it like any other title.
    ``stories`` are the cut's own, read from its plan: what the model may name a
    special day, or its subtitle, after. ``subtitle_reader`` makes the reader a
    typed film's subtitle is asked of (`film_subtitle.subtitle_reader`); without
    one, a typed film has only the subtitle typed. ``event`` works out the race or
    festival a film of one outing shows (`analysis.events.film`), asked only when no title
    was typed and the film is not of a period, people, an album or a trip.

    A special day's catalogue title travels through this same ``title_override``
    slot (see ``title_source.override_source``). A birth or a birthday is named
    by the app (`occasion_title`) in the film's language, whatever the row's
    title says; written in another language than the film's, an event is
    cleared so the model gets to reword it. With no model, or an answer the
    guards refuse, the day is its holiday or its date in the film's language
    (`special_day_title`), returned like a trip's place so the cut keeps it.
    """
    locale, first_names = _title_settings(config)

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

    if title_override:
        override_result = _title_override_result(
            title_override,
            subtitle_override,
            memory_type=memory_type,
            memory_preset_params=memory_preset_params,
            locale=locale,
            privacy_mode=privacy_mode,
        )
        if override_result is not None:
            return override_result

    from immich_memories.titles.title_routing import STATIC_TITLE_MEMORY_TYPES

    if memory_type in STATIC_TITLE_MEMORY_TYPES:
        return _titled_by_its_kind(
            enabled=enabled,
            config=config,
            memory_type=memory_type,
            date_range=date_range,
            person_names=person_names,
            preset_params=memory_preset_params,
            clips=clips,
            subtitle_override=subtitle_override,
            stories=stories,
            subtitle_reader=subtitle_reader,
        )

    if outing := _outing_title(
        memory_type, memory_preset_params, locale, [] if privacy_mode else clips
    ):
        return outing, subtitle_override, TitleSource.OCCASION

    own = special_day_title(config, memory_preset_params, memory_type, date_range.start)
    if place := _trip_place_title(memory_type, memory_preset_params, locale):
        own = place, TitleSource.PLACE
    llm_config = config.llm
    if not _asks_the_model(
        enabled=enabled,
        opted_in=config.title_screens.llm_titles,
        memory_type=memory_type,
        configured=bool(llm_config.enabled and llm_config.model),
    ):
        return _without_model(own, subtitle_override)

    from immich_memories.titles.catalogue_translation import translated_card

    if card := translated_card(
        memory_type=memory_type,
        params=memory_preset_params,
        locale=locale,
        reader=None if privacy_mode else subtitle_reader,
        stories=stories,
        people=person_names,
    ):
        return card.title, subtitle_override or card.subtitle, TitleSource.MODEL

    title, subtitle, source = _model_suggested_title(
        ask=ask,
        memory_type=memory_type,
        config=config,
        llm_config=llm_config,
        date_range=date_range,
        person_names=person_names,
        clips=clips,
        memory_preset_params=memory_preset_params,
        album_lookup=album_lookup,
        subtitle_override=subtitle_override,
        stories=stories,
    )
    if title is None:
        return _without_model(own, subtitle)
    return title, subtitle, source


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
