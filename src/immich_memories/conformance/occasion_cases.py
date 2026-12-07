"""A synthetic event, named from its pictures' facts through the text bank the scan uses."""

from functools import partial

from immich_memories.analysis.special_days.event_title import EventTitle
from immich_memories.config.models.llm import LLMConfig
from immich_memories.conformance.fixtures import race_assets, scratch_store
from immich_memories.conformance.runtime import Case


def title(llm: LLMConfig) -> str:
    assets = race_assets()
    captions = {asset.id: asset.llm_description for asset in assets}
    with scratch_store() as (_, store):
        titled = EventTitle(llm, store, captions=captions)(assets)
    assert any(word in titled.lower() for word in ("race", "cycling", "cyclist")), (
        "the event's title lost the cycling evidence"
    )
    return "names the cycling race from its pictures' facts"


def occasion_cases(llm: LLMConfig) -> tuple[Case, ...]:
    return (
        Case(
            "occasion title",
            partial(title, llm),
            frozenset(
                {
                    "analysis.special_days.event_title:_ask",
                    "analysis.judgments.text_gateway:QueryTextRequester._transported",
                }
            ),
        ),
    )
