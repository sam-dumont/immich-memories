"""Each probe calls its production feature and checks the returned meaning."""

import asyncio
from functools import partial

from immich_memories.config.models.llm import LLMConfig
from immich_memories.conformance.audience_cases import audience_cases
from immich_memories.conformance.catalogue_cases import catalogue_cases
from immich_memories.conformance.editorial_cases import editorial_cases
from immich_memories.conformance.episode_cases import episode_cases
from immich_memories.conformance.event_cases import event_cases
from immich_memories.conformance.fixtures import scratch_judge
from immich_memories.conformance.free_text_cases import free_text_cases
from immich_memories.conformance.lexical_cases import lexical_cases
from immich_memories.conformance.music_cases import music_cases
from immich_memories.conformance.occasion_cases import occasion_cases
from immich_memories.conformance.runtime import Case
from immich_memories.conformance.vision_cases import vision_cases
from immich_memories.titles.film_subtitle import read_subtitle
from immich_memories.titles.llm_titles import MemoryTitleFacts, generate_title_with_llm


def title(llm: LLMConfig) -> str:
    answer = asyncio.run(
        generate_title_with_llm(
            "special_day",
            "en",
            "2030-06-01",
            "2030-06-01",
            1,
            facts=MemoryTitleFacts(occasion_name="Chess tournament"),
            llm_config=llm,
        )
    )
    assert answer is not None, (
        "title response failed to parse, or was refused by a guard "
        "(an invented name, a missing year, a missing place)"
    )
    assert "chess" in answer.title.casefold(), "title did not name the chess tournament"
    named = f"{answer.title} {answer.subtitle or ''}"
    assert "2030" in named, "title dropped the year the template would show"
    return "title names the chess tournament and keeps its year"


def trip_title(llm: LLMConfig) -> str:
    answer = asyncio.run(
        generate_title_with_llm(
            "trip",
            "en",
            "2030-06-01",
            "2030-06-07",
            7,
            daily_locations=[
                "Day 1: driving from Reykjavik to Vik",
                "Day 3: driving onward to Hofn",
                "Day 5: driving onward to Akureyri",
            ],
            country="Iceland",
            facts=MemoryTitleFacts(place="Iceland"),
            clip_descriptions=["A week driving around Iceland, moving to a new town each night."],
            llm_config=llm,
        )
    )
    assert answer is not None, (
        "trip title failed to parse, or was refused by a guard "
        "(an invented name, a missing year, a missing place)"
    )
    assert "iceland" in answer.title.lower(), "trip title lost its recorded place"
    assert "2030" in f"{answer.title} {answer.subtitle or ''}", (
        "trip title dropped the year the template would show"
    )
    assert answer.trip_type == "road_trip", "driving itinerary was not classified as a road trip"
    assert answer.map_mode is not None, "trip returned no valid map mode"
    return "names Iceland, keeps its year, and classifies the moving driving itinerary"


def film_subtitle(llm: LLMConfig) -> str:
    thesis = "Avery turned five: a cake with candles at home, with Kit. Later, a swim in the lake."
    with scratch_judge(llm) as judge:
        answer = read_subtitle(
            judge, title="June 2030", thesis=thesis, places=("Lake Town",), locale="en"
        )
    assert answer is not None, (
        "subtitle failed to parse, came back empty, or failed a check "
        "(a date, a place list, an unbacked name, the title again, filler)"
    )
    told = answer.casefold()
    assert any(word in told for word in ("birthday", "cake", "candle", "five", "avery")), (
        "subtitle did not say what the period was about"
    )
    return "subtitle passes every check and names the birthday the period was about"


def cases(llm: LLMConfig) -> tuple[Case, ...]:
    return (
        Case(
            "titles",
            partial(title, llm),
            frozenset(
                {
                    "titles.llm_titles:generate_title_with_llm",
                }
            ),
        ),
        Case(
            "film subtitle",
            partial(film_subtitle, llm),
            frozenset({"titles.film_subtitle:read_subtitle"}),
        ),
        Case(
            "trip title and route",
            partial(trip_title, llm),
            frozenset({"titles.llm_titles:generate_title_with_llm"}),
        ),
        *free_text_cases(llm),
        *lexical_cases(llm),
        *occasion_cases(llm),
        *music_cases(llm),
        *vision_cases(llm),
        *catalogue_cases(llm),
        *episode_cases(llm),
        *editorial_cases(llm),
        *audience_cases(llm),
        *event_cases(llm),
    )
