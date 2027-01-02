"""Check a saved or translated line against its own card and the cut it describes.

The conformance probe may ask for a candidate subtitle. Film generation uses the
same checks on existing lines without commissioning new ones.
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
    """Exercise the reader and the checks for the model conformance probe."""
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
    return checked_period_subtitle(
        answer,
        title=title,
        thesis=thesis,
        places=places,
        locale=locale,
        summary=summary,
        stories=stories,
        memory_type=memory_type,
    )


def checked_period_subtitle(
    answer: object,
    *,
    title: str,
    thesis: str,
    places: Sequence[str],
    locale: str,
    summary: str | None,
    stories: Sequence[FilmStory],
    memory_type: str | None,
) -> str | None:
    """A saved line is kept only if the final cut still backs it."""
    if memory_type in {"year", "year_in_review"} and len(stories) < 2:
        return None
    subject = summary or thesis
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
    if len(stories) > 1 and not _covers_stories(subtitle, stories, places, locale, memory_type):
        return None
    return subtitle


def _covers_stories(
    subtitle: str,
    stories: Sequence[FilmStory],
    places: Sequence[str],
    locale: str,
    memory_type: str | None,
) -> bool:
    """The same person or town in every story cannot turn one scene into a theme."""
    names = [name for story in stories for name in story.people]
    subjects = {word for name in (*names, *places) for word in _content(name, locale)}
    theme = {
        word
        for word in _content(subtitle, locale)
        if word not in subjects and not word.startswith(_FILLER_STEMS)
    }
    # A name may appear only in the prose. One shared word is weak evidence when
    # one story alone accounts for the rest of the line.
    overlap = [
        len(theme.intersection(_content(f"{story.name} {story.purpose}", locale)))
        for story in stories
    ]
    strongest = max(overlap)
    covered = [
        story for story, count in zip(stories, overlap, strict=True) if count > strongest / 2
    ]
    if len(covered) <= len(stories) / 2:
        return False
    # One occasion can have separate stories for its preparation, party and meal.
    # Older plans have no days; only use dates the cut actually supplied.
    days = {day for story in covered for day in story.days}
    if len(days) != 1:
        return True
    return memory_type not in {"year", "year_in_review"} and all(
        days.issuperset(story.days) for story in stories
    )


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
    joined = re.split(rf"{re.escape(join)}| & ", stem, flags=re.IGNORECASE)
    parts = {_phrase(part) for item in joined for part in item.split(",") if part.strip()}
    locations = {_phrase(town) for town in towns}
    if not parts & locations or parts <= locations:
        return False
    known = {_phrase(name) for name in names}
    known.update([name.split()[0] for name in known if name])
    # A model sometimes uses a first name only the summary supplied. Be conservative
    # about a bare name joined to a known town, without treating a phrase as a name.
    if len(joined) == 2:
        known.update(_phrase(item) for item in joined if item.isalpha() and item.istitle())
    return parts <= known | locations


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


def stock_line(text: str, locale: str) -> bool:
    """A heading about spending time or sharing moments supplies no occasion."""
    words = _content(text, locale)
    if not words:
        return True
    if words[0] in {"action", "moment", "moments", "temps", "time"}:
        return True
    return all(word.startswith(_FILLER_STEMS) for word in words) or (
        len(words) >= 2
        and words[0].startswith(("famil", "jour", "day"))
        and words[1].startswith(("time", "famil", "moment", "temps", "day", "jour"))
    )


def describes_day(title: str, place: str, stories: FilmStories | None, locale: str) -> bool:
    """Keep a saved subject only when the cut describes it in the chosen language."""
    if not stories or not stories.summary or stories.summary_locale != locale:
        return False
    if not title.endswith(place) or any(c.isdigit() for c in title):
        return False
    subject = title.removesuffix(place)
    if stock_line(subject, locale):
        return False
    # A name alone tells us who was there, never what happened.
    people = {
        w for story in stories.stories for name in story.people for w in _content(name, locale)
    }
    words = _content(subject, locale)
    summary = _content(stories.summary, locale)
    return (
        bool(words)
        and not people.intersection(words)
        and all(any(word.startswith(root) for word in summary) for root in words)
    )


def trip_caption(
    line: str | None, title: str, stories: FilmStories | None, locale: str
) -> str | None:
    """Retain a saved route across the trip, but drop a line naming only one scene."""
    if not line or stock_line(line, locale) or _phrase(line) == _phrase(title):
        return None
    if not stories or len(stories.stories) < 2:
        return line
    places = _places_named(line.lower(), stories.places)
    if len(places) >= 2:
        return line
    words = set(_content(line, locale))
    matches = [
        words.intersection(_content(f"{story.name} {story.purpose}", locale))
        for story in stories.stories
    ]
    # A translated line need not share words with the story labels.
    if sum(bool(match) for match in matches) == 1 and max(map(len, matches)) > 1:
        return None
    return line


def _generic_day_line(
    subtitle: str, stories: FilmStories, people: Sequence[str], locale: str
) -> bool:
    """An outing's people cannot substantiate stock wording about where it happened."""
    who = [*people, *(name for story in stories.stories for name in story.people)]
    subjects = {word for person in who for word in _content(person, locale)}
    words = [w for w in _content(subtitle, locale) if w not in subjects]
    return bool(words) and all(w.startswith(_FILLER_STEMS) for w in words)


def checked_day_lines(
    title: str,
    subtitle: str | None,
    *,
    params: dict,
    stories: FilmStories | None,
    people: Sequence[str],
    locale: str,
    translated: bool = False,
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
    if not subtitle:
        return title, None
    if stories and not translated and _generic_day_line(subtitle, stories, people, locale):
        return title, None
    above = _places_named(title.lower(), places)
    below = _places_named(subtitle.lower(), places)
    if above and below and above.isdisjoint(below):
        return _without_subtitle(title, subtitle)
    return title, subtitle


def _repeats(lowered: str, mine: list[str], title: str, locale: str) -> bool:
    if mine and set(mine) <= set(_content(title, locale)):
        return True
    return difflib.SequenceMatcher(None, lowered, title.lower()).ratio() >= _SAME_AS_TITLE
