"""An event's title, written by the reader from a short list of what its pictures record.

The only special-day question a model is asked. Births, birthdays and holidays are named by the
app (`titles.film_title.occasion_title`); an event is named from where it was, what the activity
heads saw people doing, and four of its captions. No one's name is in the facts and no one's name
may be in the title: an event's title says what happened, and the people who happened to be in
the pictures are not what it was about. The answer goes through the same guard as every
special-day title (`title.title_the_day_can_keep`).
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from immich_memories.analysis.facts.line_fields import DOING
from immich_memories.analysis.judgments.strict_json import final_json_object
from immich_memories.analysis.llm.failures import stop_if_this_is_our_bug
from immich_memories.analysis.places.home_radius import near_home_of
from immich_memories.analysis.special_days import detection
from immich_memories.analysis.special_days.title import (
    names_someone,
    title_language,
    title_the_day_can_keep,
)

if TYPE_CHECKING:
    from immich_memories.db import Store

logger = logging.getLogger(__name__)

# On the prompt's first line, so a banked title from an older prompt is asked again.
EVENT_TITLE_VERSION = "special-day-event-title-v2"

_PROMPT = """Name the event these pictures from a family's photo library show, for the title of its film. {version}
{facts}

Was it an event (a race, a wedding, a concert, a festival...), or an ordinary day (playing, meals,
a walk, time with family)? If an event, its title in {language}, at most 6 words: what the event
was. No one's name, not the date, and not a place on its own. Use only these facts.
JSON only: {{"event":"yes or no","title":"..."}}"""

# A title of six words in JSON; thinking, where a host does it, is budgeted beside this.
_ANSWER_TOKENS = 60
_TIMEOUT_SECONDS = 300
_TOWNS = 2
_DOING_SHOWN = 3
_CAPTIONS = 4
_CAPTION_CHARS = 140


@dataclass(frozen=True)
class EventFacts:
    """What an event's title is written from."""

    pictures: int
    hours: int
    near_home: bool | None
    towns: Counter[str]
    acts: Counter[str]
    said: Sequence[str]


def facts_text(facts: EventFacts) -> str:
    """The facts as the prompt lists them: size and place, what the pictures show, a few captions."""
    near = {True: "near home", False: "away from home", None: "place not recorded"}[facts.near_home]
    lines = [f"THE EVENT: {facts.pictures} pictures over {facts.hours} hours, {near}."]
    if facts.towns:
        lines.append("WHERE: " + "; ".join(town for town, _n in facts.towns.most_common(_TOWNS)))
    doing: Counter[str] = Counter()
    for label, count in facts.acts.items():
        if word := DOING.get(label):
            doing[word] += count
    if doing:
        shown = doing.most_common(_DOING_SHOWN)
        lines.append("WHAT THE PICTURES SHOW: " + ", ".join(f"{w} ({c})" for w, c in shown))
    if facts.said:
        lines.append("SOME OF THEM, in order:")
        lines += [f"- {said[:_CAPTION_CHARS]}" for said in facts.said]
    return "\n".join(lines)


def title_prompt(facts: EventFacts, locale: str) -> str:
    """The question that asks an event's title in `locale`'s language from its facts."""
    return _PROMPT.format(
        version=EVENT_TITLE_VERSION, facts=facts_text(facts), language=title_language(locale)
    )


class ReaderFailed(RuntimeError):
    """The reader could not be asked, or gave nothing readable: the event is left unnamed."""


@dataclass(frozen=True)
class EventTitle:
    """Names an event from its pictures' facts with the configured reader."""

    llm_config: Any
    judgments: Store | None
    locale: str = "en"
    home: tuple[float, float] | None = None
    captions: Mapping[str, str] | None = None
    # Asset id -> the activity head's label.
    activities: Mapping[str, str] = field(default_factory=dict)

    def __call__(self, pictures: list) -> str:
        """The event's title, or "" when the reader sees no event in the facts, or its title
        claims what the pictures do not show or names someone. Raises `ReaderFailed` when there was no answer to judge."""
        facts = self.facts_of(pictures)
        evidence = facts_text(facts)
        written = self._written(title_prompt(facts, self.locale))
        if not written:
            return ""
        if names_someone(written, pictures):
            logger.info("Dropping %r: an event's title names no one", written)
            return ""
        return title_the_day_can_keep(written, pictures, evidence=evidence, locale=self.locale)

    def facts_of(self, pictures: list) -> EventFacts:
        """The facts of an event from the pictures a film of it is cut from."""
        exifs = [exif for a in pictures if (exif := getattr(a, "exif_info", None))]
        located = [
            (e.latitude, e.longitude) for e in exifs if getattr(e, "latitude", None) is not None
        ]
        described = [a for a in pictures if detection.described_by(a, self.captions)]
        return EventFacts(
            pictures=len(pictures),
            hours=detection.active_hours(pictures),
            near_home=near_home_of(self.home, located),
            towns=Counter(city for e in exifs if (city := getattr(e, "city", None))),
            acts=Counter(label for a in pictures if (label := self.activities.get(a.id))),
            said=tuple(
                str(detection.described_by(a, self.captions))
                for a in detection.sample_across_day(described, count=_CAPTIONS)
            ),
        )

    def _written(self, prompt: str) -> str:
        try:
            raw = _ask(prompt, self.llm_config, self.judgments)
        except Exception as exc:  # noqa: BLE001 - an unreachable model names nothing
            stop_if_this_is_our_bug(exc, "special-day event title")
            raise ReaderFailed(f"the reader failed ({type(exc).__name__})") from exc
        if not raw or not _readable(raw):
            raise ReaderFailed("the reader's answer could not be read")
        return _title_in(raw)


def _ask(prompt: str, llm_config: Any, judgments: Store | None) -> str:
    """One title question, banked when a store is given so a repeated scan pays for it once."""
    if judgments is None:
        from immich_memories.analysis.llm.query import query_llm

        return asyncio.run(
            query_llm(
                prompt,
                llm_config,
                temperature=0.1,
                timeout_seconds=_TIMEOUT_SECONDS,
                response_format={"type": "json_object"},
            )
        )
    from immich_memories.analysis.judgments.text_gateway import QueryTextRequester
    from immich_memories.analysis.judgments.text_request import TextRequest

    request = TextRequest(
        prompt=prompt,
        llm_config=llm_config,
        judgments=judgments,
        max_tokens=_ANSWER_TOKENS,
        timeout_seconds=_TIMEOUT_SECONDS,
        json_object=True,
        response_format={"type": "json_object"},
        json_fields=("event", "title"),
    )
    return asyncio.run(QueryTextRequester().request(request, accepts=_readable)).raw


def _answer(raw: str | None) -> dict[str, Any] | None:
    return final_json_object(raw) if raw else None


def _readable(raw: str) -> bool:
    """A yes with a title, or a no; a "no" needs no title, and small models send it as null."""
    answer = _answer(raw) or {}
    event = str(answer.get("event", "")).strip().lower()
    return event == "no" or (event == "yes" and isinstance(answer.get("title"), str))


def _title_in(raw: str | None) -> str:
    answer = _answer(raw) or {}
    title = answer.get("title")
    if str(answer.get("event", "")).strip().lower() != "yes" or not isinstance(title, str):
        return ""
    return title.strip()
