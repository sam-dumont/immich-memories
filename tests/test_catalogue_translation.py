"""A catalogue heading in another language is a translation job, not a new title."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from immich_memories.config.loader import Config
from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_title import resolve_film_title
from immich_memories.titles.title_source import TitleSource

TITLE = "Moving to Hillford"
SUBTITLE = "Boxes in the garden"
FRENCH = "Déménagement à Hillford"
BELOW = "Des cartons dans le jardin"


class Reader:
    def __init__(self, title: str = FRENCH, subtitle: str = BELOW) -> None:
        self.answer = json.dumps({"title": title, "subtitle": subtitle})
        self.prompts: list[str] = []

    def ask(self, stage: str, prompt: str, max_tokens: int = 260, **kwargs: Any) -> str:
        self.prompts.append(prompt)
        return self.answer


def _card(reader: Reader, **options: Any):
    day = datetime(2025, 6, 24)
    config = Config(title_screens={"locale": "fr", "llm_titles": True})
    config.llm = config.llm.model_copy(update={"enabled": True, "model": "reader"})
    row = {"day": day.date(), "title": TITLE, "subtitle": SUBTITLE, "title_locale": "en"}
    return resolve_film_title(
        enabled=options.pop("enabled", None),
        title_override=options.pop("title_override", TITLE),
        subtitle_override=options.pop("subtitle_override", SUBTITLE),
        config=config,
        clips=[],
        person_names=[],
        memory_type="special_day",
        date_range=DateRange(start=day, end=day.replace(hour=23)),
        memory_preset_params=row,
        ask=lambda **_: None,
        subtitle_reader=lambda: reader,
        **options,
    )


def test_the_film_translates_both_lines_of_the_catalogue_card() -> None:
    reader = Reader()
    assert _card(reader) == (FRENCH, BELOW, TitleSource.MODEL)
    [prompt] = reader.prompts
    assert TITLE in prompt and SUBTITLE in prompt and "French" in prompt
