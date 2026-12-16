"""A film's Immich label, built from a run's own record (#2505).

The CLI, the web upload and the automation retry all describe the film the same way: this is
the one place that gathers the facts (title, memory type, dates, and the plan's summary and
stories) and hands them to `film_label`. A retry rebuilds the label from the stored run, so it
reads what the first attempt would have read.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from immich_memories import __version__
from immich_memories.api.film_label import FilmLabel, film_label, provenance_tags, years_shown
from immich_memories.memory_types.holiday_params import kept_title_stands, with_the_cuts_holiday
from immich_memories.operations.storyboard import PLAN_FILE

if TYPE_CHECKING:
    from immich_memories.config.loader import Config
    from immich_memories.db import Store
    from immich_memories.tracking.models import RunMetadata

logger = logging.getLogger(__name__)


# The film-type names the web client shows (`web/src/lib/labels.ts`), whose translations every
# language's UI catalogue already carries.
_TYPE_NAMES = {
    "year_in_review": "Year in Review",
    "season": "Season",
    "person_spotlight": "Person Spotlight",
    "multi_person": "Multi-Person",
    "monthly_highlights": "Monthly Highlights",
    "on_this_day": "On This Day",
    "album": "Album",
    "trip": "Trip",
    "holiday": "Holiday",
    "special_day": "Special day",
}
# A film with no memory type, as `web/src/lib/labels.ts` names it.
_DATE_RANGE_NAME = "Custom date range"


def memory_type_label(memory_type: str | None, locale: str = "en") -> str | None:
    """The memory type as the film-type list names it, in the film's language.

    English is in sentence case ("Monthly highlights"); another language takes the name its
    UI catalogue gives the type ("Moments du mois"), as its translator wrote it.
    """
    if not memory_type:
        return None
    from immich_memories.memory_types import list_memory_types

    name = _TYPE_NAMES.get(memory_type) or next(
        (e["name"] for e in list_memory_types() if e["type"] == memory_type),
        memory_type.replace("_", " "),
    )
    return _ui_name(name, locale)


def date_range_film_label(locale: str = "en") -> str:
    """What the film-type list calls a film made from a date range and no memory type."""
    return _ui_name(_DATE_RANGE_NAME, locale)


def _ui_name(name: str, locale: str) -> str:
    from immich_memories.i18n import get_translator

    translated = get_translator(locale, "ui").gettext(name)
    return _sentence(name) if locale == "en" or translated == name else translated


def film_type_label(
    memory_type: str | None, preset_params: Mapping[str, Any], locale: str = "en"
) -> str | None:
    """The type a film is filed under: a birthday or birthdays film is a birthday, in the
    film's language, not one more person film; every other film is its memory type."""
    if memory_type == "person_spotlight" and preset_params.get("birthday"):
        from immich_memories.i18n import film_text

        return film_text("film_type.birthday", locale)
    return memory_type_label(memory_type, locale)


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:].lower()


def _as_date(value: date | datetime | None) -> date | None:
    return value.date() if isinstance(value, datetime) else value


def _summary_in(story: Mapping[str, Any], locale: str, *, model_text: bool) -> str:
    """The plan's summary when it is in the film's language, else none (#2535).

    None either while model-written text is off (`title_screens.llm_titles`): the description
    is then the title alone, for a cut summarised before the setting existed as well.

    A cut rendered again in another language, or one made before the summary recorded its
    language, would describe a French film in English: the description is then its title.
    Places a summary lists more than once are said once.
    """
    if not model_text or story.get("thesis_locale") != locale:
        return ""
    from immich_memories.analysis.structure.film_summary import one_place_once

    places = [
        p
        for e in story.get("episodes") or ()
        if isinstance(e, Mapping)
        for p in e.get("places") or ()
    ]
    return one_place_once(str(story.get("thesis") or ""), [str(p) for p in places], locale)


def _ordinary_case(
    title: str | None, memory_type: str | None, params: Mapping[str, Any], locale: str
) -> str | None:
    """The title with a trip's title-card capitals in ordinary case, as other films read."""
    if not title or memory_type != "trip":
        return title
    from immich_memories.generate_privacy import generate_trip_title_text

    shouted = generate_trip_title_text(dict(params), locale)
    if not shouted or shouted not in title:
        return title
    return title.replace(
        shouted, generate_trip_title_text(dict(params), locale, capitals=False) or shouted
    )


def _read_plan_story(attempt_dir: Path | None) -> Mapping[str, Any]:
    if attempt_dir is None:
        return {}
    try:
        plan = json.loads((Path(attempt_dir) / PLAN_FILE).read_text())
    except (OSError, ValueError):
        return {}
    story = plan.get("story") if isinstance(plan, Mapping) else None
    return story if isinstance(story, Mapping) else {}


def _title_of_the_cut(
    config: Config,
    *,
    title: str | None,
    subtitle: str | None,
    attempt_dir: Path | None,
    memory_type: str | None,
    start: date | None,
    end: date | None,
    person_name: str | None,
    preset_params: Mapping[str, Any] | None,
    years: list[int],
) -> str | None:
    """The title screen the film opens on: the title given, the one the cut kept with its
    subtitle, else the template's. A birthday's template title is only the year; its
    subtitle says whose birthday it is."""
    from immich_memories.processing.render_inputs import read_cut_titles

    kept = read_cut_titles(attempt_dir) if attempt_dir is not None else None
    if title:
        return _screen(title, subtitle)
    if (
        kept
        and kept.title
        and kept_title_stands(kept.preset_params, memory_type=memory_type, source=kept.source)
    ):
        return _screen(kept.title, kept.subtitle)
    if start is None or end is None:
        return None
    from immich_memories.timeperiod import DateRange
    from immich_memories.titles.film_title import template_title

    params = _preset_params(preset_params, kept)
    return _screen(
        *template_title(
            config,
            memory_type=memory_type,
            date_range=DateRange(
                datetime.combine(start, time.min), datetime.combine(end, time.min)
            ),
            person_name=person_name,
            preset_params=params,
            years=years,
        )
    )


def _preset_params(given: Mapping[str, Any] | None, kept: Any) -> dict[str, Any]:
    return dict(given or (kept.preset_params if kept else {}))


def _screen(title: str, subtitle: str | None) -> str:
    from immich_memories.api.film_label import DESCRIPTION_SEPARATOR

    return DESCRIPTION_SEPARATOR.join(part for part in (title, subtitle) if part)


@dataclass(frozen=True)
class _Cut:
    """What a film's label and its title are both read from."""

    locale: str
    story: Mapping[str, Any]
    episodes: list[Mapping[str, Any]]
    params: dict[str, Any]
    title: str | None


def _read_cut(
    config: Config,
    *,
    memory_type: str | None,
    start: date | None,
    end: date | None,
    attempt_dir: Path | None,
    title: str | None,
    subtitle: str | None,
    person_name: str | None,
    preset_params: Mapping[str, Any] | None,
) -> _Cut:
    from immich_memories.i18n import resolve_film_locale
    from immich_memories.processing.render_inputs import read_cut_titles

    locale = resolve_film_locale(config.title_screens.locale)
    story = _read_plan_story(attempt_dir)
    episodes = [e for e in story.get("episodes") or () if isinstance(e, Mapping)]
    kept = read_cut_titles(attempt_dir) if attempt_dir is not None else None
    params = with_the_cuts_holiday(
        _preset_params(preset_params, kept),
        memory_type=memory_type,
        start=start,
        end=end,
        config=config,
    )
    screen = _title_of_the_cut(
        config,
        title=title,
        subtitle=subtitle,
        attempt_dir=attempt_dir,
        memory_type=memory_type,
        start=start,
        end=end,
        person_name=person_name,
        preset_params=params,
        # The years the cut shows, as the title screen read them: a holiday's span.
        years=years_shown(episodes, start, end),
    )
    return _Cut(
        locale, story, episodes, params, _ordinary_case(screen, memory_type, params, locale)
    )


def label_for_cut(
    config: Config,
    *,
    memory_type: str | None,
    date_start: date | datetime | None,
    date_end: date | datetime | None,
    attempt_dir: Path | None,
    title: str | None = None,
    subtitle: str | None = None,
    person_name: str | None = None,
    preset_params: Mapping[str, Any] | None = None,
    made_with: str | None = None,
    made_on: date | None = None,
) -> FilmLabel | None:
    """The label for one film, or None when it cannot be built: a label never stops an upload.

    `made_with` and `made_on` are the release that made the film and the day it was made: they
    tag every upload, whether or not the install opted into the film tags.
    """
    start, end = _as_date(date_start), _as_date(date_end)
    try:
        cut = _read_cut(
            config,
            memory_type=memory_type,
            start=start,
            end=end,
            attempt_dir=attempt_dir,
            title=title,
            subtitle=subtitle,
            person_name=person_name,
            preset_params=preset_params,
        )
        label = film_label(
            title=cut.title,
            summary=_summary_in(cut.story, cut.locale, model_text=config.title_screens.llm_titles),
            type_label=film_type_label(memory_type, cut.params, cut.locale),
            date_start=start,
            date_end=end,
            episodes=cut.episodes,
        )
        # The type, year and story tags are opt-in (`upload.film_tags`); the description and
        # the provenance tags are not.
        kept_tags = label.tags if config.upload.film_tags else ()
        return replace(label, tags=(*kept_tags, *provenance_tags(made_with, made_on)))
    except Exception as exc:  # WHY: the film is finished; a label we cannot build must not fail it
        logger.warning("Uploading without a description and tags: %s", type(exc).__name__)
        return None


def title_for_run(config: Config, run: RunMetadata, *, store: Store) -> str | None:
    """The title the run's film opens on, in the film's language, or None when it has none.

    The same title the Immich description starts with; a notification names the film by it.
    """
    from immich_memories.operations.run_index import attempt_dir_for_run

    try:
        attempt_dir = attempt_dir_for_run(run.run_id, store=store)
    except Exception:  # WHY: a store that cannot say still leaves a title from the run's dates
        attempt_dir = None
    try:
        return _read_cut(
            config,
            memory_type=run.memory_type,
            start=_as_date(run.date_range_start),
            end=_as_date(run.date_range_end),
            attempt_dir=attempt_dir,
            title=None,
            subtitle=None,
            person_name=run.person_name,
            preset_params=None,
        ).title
    except Exception as exc:  # WHY: a notice is worth sending without its film's title
        logger.warning("Notifying without the film's title: %s", type(exc).__name__)
        return None


@dataclass(frozen=True)
class AlbumWords:
    """What an album made of a run's cut is called, and what it says about itself."""

    name: str
    description: str | None


def album_words_for_run(config: Config, run: RunMetadata, *, store: Store) -> AlbumWords:
    """The film's title as its upload is described, in the film's language, and its summary.

    The summary is the one sentence the description of an uploaded film carries; a run with
    none (model-written text off, or another language) gets no description. A run whose title
    cannot be read is named by its dates.
    """
    from immich_memories.operations.run_index import attempt_dir_for_run

    attempt_dir = attempt_dir_for_run(run.run_id, store=store)
    start, end = _as_date(run.date_range_start), _as_date(run.date_range_end)
    cut = _read_cut(
        config,
        memory_type=run.memory_type,
        start=start,
        end=end,
        attempt_dir=attempt_dir,
        title=None,
        subtitle=None,
        person_name=run.person_name,
        preset_params=None,
    )
    summary = _summary_in(cut.story, cut.locale, model_text=config.title_screens.llm_titles)
    dates = " to ".join(dict.fromkeys(d.isoformat() for d in (start, end) if d))
    return AlbumWords(name=cut.title or dates or "Immich Memories", description=summary or None)


def _shown_as(
    label: FilmLabel | None,
    config: Config,
    film: str | Path | None,
    *,
    memory_type: str | None,
    person_name: str | None,
    preset_params: Mapping[str, Any] | None,
) -> FilmLabel | None:
    """The label with the file name Immich shows for the film, in the film's language."""
    if not film:
        return label
    from immich_memories.operations.shown_film_name import shown_film_name_for

    try:
        disk_name = Path(film).name
        shown = shown_film_name_for(
            config,
            disk_name,
            memory_type=memory_type,
            person_name=person_name,
            preset_params=preset_params,
        )
    except Exception as exc:  # WHY: the film keeps its own name when a better one cannot be built
        logger.warning("Uploading under the file's own name: %s", type(exc).__name__)
        return label
    if shown == disk_name:
        return label
    return replace(label or FilmLabel(), file_name=shown)


def label_for_params(params: Any, film_path: Path | None = None) -> FilmLabel | None:
    """The label for the film a `generate` run just made, from its parameters.

    `film_path` is the file being uploaded: Immich shows its name in the film's language.
    """
    try:
        label = label_for_cut(
            params.config,
            memory_type=params.memory_type,
            date_start=params.date_start,
            date_end=params.date_end,
            attempt_dir=params.editorial_attempt_dir,
            title=params.title,
            subtitle=params.subtitle,
            person_name=params.person_name,
            preset_params=params.memory_preset_params,
            # This process made the film, today.
            made_with=__version__,
            made_on=date.today(),
        )
    except Exception as exc:  # WHY: a label we cannot build must not fail a finished film
        logger.warning("Uploading without a description and tags: %s", type(exc).__name__)
        label = None
    try:
        return _shown_as(
            label,
            params.config,
            film_path,
            memory_type=params.memory_type,
            person_name=params.person_name,
            preset_params=params.memory_preset_params,
        )
    except Exception as exc:  # WHY: the film keeps its own name when its parameters cannot say
        logger.warning("Uploading under the file's own name: %s", type(exc).__name__)
        return label


def label_for_run(config: Config, run: RunMetadata, *, store: Store) -> FilmLabel | None:
    """The label for a stored run, from its attempt folder: what a retry or a web upload sends."""
    from immich_memories.operations.run_index import attempt_dir_for_run

    try:
        attempt_dir = attempt_dir_for_run(run.run_id, store=store)
    except Exception:  # WHY: a store that cannot say still leaves a label from the run's dates
        attempt_dir = None
    label = label_for_cut(
        config,
        memory_type=run.memory_type,
        date_start=run.date_range_start,
        date_end=run.date_range_end,
        attempt_dir=attempt_dir,
        person_name=run.person_name,
        # The run's own release and day, not the uploader's: a retry or a later upload of an
        # old run still says what made it. The server's local day, as its clock read it.
        made_with=run.app_version,
        made_on=(run.completed_at or run.created_at).astimezone().date(),
    )
    from immich_memories.processing.render_inputs import read_cut_titles

    kept = read_cut_titles(attempt_dir) if attempt_dir is not None else None
    return _shown_as(
        label,
        config,
        run.output_path,
        memory_type=run.memory_type,
        person_name=run.person_name,
        # A trip's place is in its cut's parameters, not on the run.
        preset_params=kept.preset_params if kept else None,
    )
