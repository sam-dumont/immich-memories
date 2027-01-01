"""A typed film's subtitle: what the film is about, in a few words, or nothing (#2522).

A typed film (a period, a person, a birthday, a holiday, a day across the years) is titled
by what it is and when ("Summer 2025"). Under it, the reader may say what the film is about,
written from the period thesis (`polish.period_thesis`) and the title it sits under, in the
film's language. It may answer nothing rather than write filler.

A line is shown only when it passes every check: no date, no list of places, no name the
facts don't back, not the title again, not a generic phrase, not story filler. A line that
fails one is dropped, and the film has no subtitle, as it had before.

Measured on 80 stored cuts with the small reader: 73 lines passed every check (the prompts
it was picked over: 62 and 71), at about 600 characters and 1.2 s a prompt. Opt-in with the
rest of the model-written text (`title_screens.llm_titles`).
"""

from __future__ import annotations

import difflib
import logging
import re
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from immich_memories.analysis.judgments.strict_json import bounded_model_text, final_json_object
from immich_memories.i18n import babel_locale, spoken_list
from immich_memories.titles.relationship_words import name_words
from immich_memories.titles.title_guards import calendar_words_in, invented_name
from immich_memories.titles.title_slots import close_empty_slots

if TYPE_CHECKING:
    from immich_memories.config.loader import Config
    from immich_memories.titles.film_stories import FilmStories, FilmStory

logger = logging.getLogger(__name__)

SUBTITLE_VERSION = "film-subtitle-v1"
SUBTITLE_MAX_TOKENS = 120
# A few words; an answer longer than this is refused, never cut mid-word on the card.
SUBTITLE_MAX_CHARS = 120

_PROMPT = """A family film is titled "{title}". {version}
Its period: {thesis}

Give it a subtitle of 2 to 6 words in {language}: the one thing the period was about (its
occasion, or what they did), with a first name only if the period names one. Cover the whole
film. If only one scene fits, leave it blank. Never the title
again, never a date or a place. Only these facts. If the period says
nothing the title does not already say, answer an empty subtitle: a blank line beats filler.
JSON only: {{"subtitle":"..."}}"""

_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
_NUMERIC_DATE = re.compile(r"\b\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?\b|\b(?:1er|\d{1,2}e)\b")
_WORD = re.compile(r"[\w'-]+")
_STOP = frozenset({
    "a", "an", "the", "and", "of", "in", "on", "at", "to", "with", "for", "from", "by", "its",
    "it", "this", "that", "his", "her", "their", "our",
    "le", "la", "les", "l", "un", "une", "des", "du", "de", "d", "et", "à", "au", "aux", "en",
    "dans", "sur", "avec", "pour", "par", "chez", "sa", "son", "ses", "leur", "leurs", "ce",
    "cette", "ces", "qui", "que", "est", "sont", "été", "ou",
})  # fmt: skip
# Phrases that say nothing about any film in particular.
_GENERIC = (
    "spent time",
    "together",
    "the people",
    "the family",
    "various",
    "moments",
    "ensemble",
    "la famille",
    "les gens",
    "divers",
    "passé du temps",
)
# Story words that say nothing, by stem, so plural and inflected forms match too
# ("journées", "sorties"): a line made only of these is filler.
_FILLER_STEMS = (
    "jour", "journ", "sortie", "moment", "souvenir", "maison", "famil", "quotidien", "ordinaire",
    "promenade", "balade", "vie", "temps", "ensemble", "partag", "instant", "activit", "loisir",
    "day", "outing", "home", "family", "time", "together", "life", "everyday", "ordinary",
    "walk", "memor", "simple", "doux", "douce", "beau", "belle", "joie", "bonheur",
    "heureu", "petit", "grand", "plein", "air", "nature", "été", "hiver", "printemps", "automne",
    "saison", "année", "mois", "période",
)  # fmt: skip
# The two spellings are the same line when they are this close.
_SAME_AS_TITLE = 0.75

CHECKS = (
    "no date",
    "no place list",
    "names backed",
    "not the title",
    "not generic",
    "not filler only",
)


class SubtitleJudge(Protocol):
    """The reader, as the film summary asks it: banked by prompt."""

    def ask(
        self,
        stage: str,
        prompt: str,
        max_tokens: int = ...,
        *,
        json_object: bool = ...,
        json_fields: tuple[str, ...] = ...,
    ) -> str: ...


def subtitle_prompt(*, title: str, thesis: str, language: str) -> str:
    """The question that asks a typed film's subtitle from its thesis and its title."""
    return _PROMPT.format(title=title, version=SUBTITLE_VERSION, thesis=thesis, language=language)


def language_name(locale: str) -> str:
    """The film's language as the summary's prompt names it: "French"."""
    return str(babel_locale(locale).english_name or "English")


def read_subtitle(
    judge: SubtitleJudge,
    *,
    title: str,
    thesis: str,
    places: Sequence[str],
    locale: str,
    summary: str | None = None,
    stories: Sequence[FilmStory] = (),
    memory_type: str | None = None,
) -> str | None:
    """The reader's subtitle for this film, or None: an empty answer, an unusable one, or
    one that fails a check."""
    if memory_type in {"year", "year_in_review"} and len(stories) < 2:
        return None
    # The first reading covers whole episodes. Only the final summary counts the cut's shots.
    subject = summary or thesis
    prompt = subtitle_prompt(title=title, thesis=subject, language=language_name(locale))
    raw = judge.ask(
        "film-subtitle",
        prompt,
        max_tokens=SUBTITLE_MAX_TOKENS,
        json_object=True,
        json_fields=("subtitle",),
    )
    answer = (final_json_object(raw) or {}).get("subtitle")
    if not isinstance(answer, str) or len(answer.strip()) > SUBTITLE_MAX_CHARS:
        return None
    subtitle = bounded_model_text(answer, max_chars=SUBTITLE_MAX_CHARS)
    if not subtitle:
        return None
    if summary:
        words = set(_content(subtitle, locale))
        omitted = set(_content(thesis, locale)).difference(_content(summary, locale))
        if words and words <= omitted:
            return None
    if failed := failed_checks(subtitle, title=title, thesis=subject, places=places, locale=locale):
        logger.info("The film's subtitle was not shown: %s", ", ".join(failed))
        return None
    if len(stories) > 1 and not _covers_stories(subtitle, stories, places, locale):
        return None
    return subtitle


def _covers_stories(
    subtitle: str, stories: Sequence[FilmStory], places: Sequence[str], locale: str
) -> bool:
    """The same person or town in every story cannot turn one scene into a theme."""
    names = [name for story in stories for name in story.people]
    subjects = {word for name in (*names, *places) for word in _content(name, locale)}
    theme = {
        word
        for word in _content(subtitle, locale)
        if word not in subjects and not word.startswith(_FILLER_STEMS)
    }
    matches = sum(
        not theme.isdisjoint(_content(f"{story.name} {story.purpose}", locale)) for story in stories
    )
    return matches > len(stories) / 2


def failed_checks(
    subtitle: str,
    *,
    title: str,
    thesis: str,
    places: Sequence[str],
    locale: str,
) -> tuple[str, ...]:
    """The checks this subtitle fails, in `CHECKS` order; none means it may be shown."""
    lowered = subtitle.lower()
    mine = _content(subtitle, locale)
    passed = {
        "no date": not _has_date(subtitle, locale),
        "no place list": len(_places_named(lowered, places)) < 2,
        "names backed": invented_name(subtitle, "\n".join([thesis, title, *places]), locale)
        is None,
        "not the title": not _repeats(lowered, mine, title, locale),
        "not generic": not any(phrase in lowered for phrase in _GENERIC),
        "not filler only": not (mine and all(w.startswith(_FILLER_STEMS) for w in mine)),
    }
    return tuple(check for check in CHECKS if not passed[check])


def subtitle_reader(
    config: Config, attempt_dir: Path | str | None
) -> Callable[[], SubtitleJudge] | None:
    """How a run makes the reader its subtitle asks: the summary's, banked in the store and
    writing its calls beside the attempt's. None when the run kept no attempt."""
    if attempt_dir is None:
        return None
    from immich_memories.analysis.judgments.text_judge import StructureTextJudge

    return partial(StructureTextJudge, config, Path(attempt_dir))


def _calendar(locale: str) -> frozenset[str]:
    return calendar_words_in(locale) | calendar_words_in("en")


def _has_date(text: str, locale: str) -> bool:
    if _YEAR.search(text) or _NUMERIC_DATE.search(text):
        return True
    calendar = _calendar(locale)
    words = (w.casefold() for w in name_words(text))
    return any(w in calendar or (w.endswith("s") and w[:-1] in calendar) for w in words)


def _content(text: str, locale: str) -> list[str]:
    """The words that say something: no stop words, numbers or dates."""
    return [
        w
        for w in _WORD.findall(text.lower())
        if w.strip("'-") and w not in _STOP and not w.isdigit() and not _has_date(w, locale)
    ]


def _places_named(lowered: str, places: Sequence[str]) -> set[str]:
    return {
        place
        for place in places
        if len(place) > 2 and re.search(rf"(?<![\w-]){re.escape(place.lower())}(?![\w-])", lowered)
    }


def _phrase(text: str) -> str:
    """Whole words only. A model may recase them or append a year."""
    return " ".join(name_words(text.casefold()))


def broken_name_list(
    title: str,
    *,
    stories: FilmStories | None,
    people: Sequence[str],
    places: Sequence[str],
    locale: str,
) -> bool:
    """A year cannot be the last name in a list. A town and a person alone name no occasion."""
    join = spoken_list(("A", "B"), locale)[1:-1]
    year = _YEAR.search(title)
    if not year or title[year.end() :].strip(" ."):
        return False
    before = title[: year.start()]
    if before.casefold().endswith((join.casefold(), " & ")):
        return True
    names = list(people)
    towns = list(places)
    if stories:
        names.extend(name for story in stories.stories for name in story.people)
        towns.extend(stories.places)
    stem = close_empty_slots(before, locale, names)
    parts = {
        _phrase(part) for part in re.split(rf"{re.escape(join)}|,| & ", stem, flags=re.IGNORECASE)
    }
    known = {_phrase(name) for name in names}
    known.update([name.split()[0] for name in known if name])
    locations = {_phrase(town) for town in towns}
    return bool(parts & known and parts & locations and parts <= known | locations)


def _copied(line: str, foreign: Sequence[str], names: set[str]) -> bool:
    """A line lifted from a catalogue in another language, except the cut's proper names."""
    words = _phrase(line)
    if not words or words in names:
        return False
    return any(f" {words} " in f" {entry} " for entry in foreign)


def _without_subtitle(title: str, subtitle: str) -> tuple[str | None, None]:
    """When the only year went with the subtitle, let the localized date name the day."""
    if _YEAR.search(subtitle) and not _YEAR.search(title):
        return None, None
    return title, None


def checked_day_lines(
    title: str,
    subtitle: str | None,
    *,
    params: dict,
    stories: FilmStories | None,
    people: Sequence[str],
    locale: str,
) -> tuple[str | None, str | None]:
    """The model may translate a catalogue row. It cannot quote it or switch towns mid-card."""
    places = stories.places if stories else ()
    if (params.get("title_locale") or "en") != locale:
        foreign = [_phrase(params.get(key) or "") for key in ("title", "subtitle", "what")]
        names = {_phrase(name) for name in (*places, *people)}
        if stories:
            names.update(_phrase(name) for story in stories.stories for name in story.people)
        if _copied(title, foreign, names):
            return None, None
        if subtitle and _copied(subtitle, foreign, names):
            return _without_subtitle(title, subtitle)
    if subtitle:
        above = _places_named(title.lower(), places)
        below = _places_named(subtitle.lower(), places)
        if above and below and above.isdisjoint(below):
            return _without_subtitle(title, subtitle)
    return title, subtitle


def _repeats(lowered: str, mine: list[str], title: str, locale: str) -> bool:
    if mine and set(mine) <= set(_content(title, locale)):
        return True
    return difflib.SequenceMatcher(None, lowered, title.lower()).ratio() >= _SAME_AS_TITLE
