"""The event lookup's one question: which result is the event these signs belong to."""

from datetime import datetime
from functools import partial

from immich_memories.analysis.events.film import ask_the_reader
from immich_memories.analysis.events.finder import Outing, find_event
from immich_memories.analysis.events.search import Result
from immich_memories.config import Config
from immich_memories.config.models.llm import LLMConfig
from immich_memories.conformance.runtime import Case

_PAGE = "https://example.test/oakford-trail"


class _Listed:
    """A search that always lists the same three pages."""

    name = "listed"

    def search(self, query: str, region: str) -> list[Result]:  # noqa: ARG002
        return [
            Result("Hotels in Oakford", "https://example.test/hotels", "Rooms near the station"),
            Result("Oakford Trail", _PAGE, "Oakford Trail, trail running, 1 June 2030, Oakford"),
            Result(
                "Oakford town council", "https://example.test/town", "Minutes and opening hours"
            ),
        ]


def event_name(llm: LLMConfig) -> str:
    finding = find_event(
        Outing(datetime(2030, 6, 1, 9), ("Oakford",), "gb", ("en",), ("trail",)),
        search=_Listed(),
        read=lambda _url: "Oakford Trail. The race starts in Oakford on 1 June 2030.",
        ask=partial(ask_the_reader, Config(llm=llm)),
    )
    assert finding.name == "Oakford Trail", "the reader did not point at the listed race"
    assert finding.page == _PAGE, "the race's page was not the one that proved it"
    return "points at the race among other results, and its page proves it"


def event_cases(llm: LLMConfig) -> tuple[Case, ...]:
    return (
        Case(
            "event lookup",
            partial(event_name, llm),
            frozenset({"analysis.events.film:ask_the_reader"}),
        ),
    )
