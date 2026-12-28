"""A reading asks only what a film reads back, and takes what an earlier question already answered.

A film reads an episode for what happened, the pictures that stand for it and what it records.
The question library preparation used to ask had a list of rejects on top.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from immich_memories.analysis.corpus.admission import (
    EditorialDependencies,
    EditorialSelectionRequest,
    SourceScope,
    prepare_editorial_source,
)
from immich_memories.analysis.corpus.groups import project_episode_groups
from immich_memories.analysis.reading.episode_prompt import (
    EARLIER_EPISODE_PROMPT_VERSION,
    TEXT_EPISODE_PROMPT_VERSION,
)
from immich_memories.analysis.reading.episode_reader import CachedTextEpisodeReader
from immich_memories.store.episode_readings import (
    BankedEpisodeReading,
    EpisodeReadingIdentity,
    EpisodeReadingProducer,
    EpisodeReadingStore,
    EpisodeRepresentative,
)
from tests.annotation_rows import annotation_store
from tests.conftest import make_asset
from tests.test_text_episode_reader import _AnnotationLines

NOON = datetime(2026, 8, 25, 12, tzinfo=UTC)
LINES = {
    "cake": "birthday cake | with family | STARRED",
    "candles": "blowing out the candles | with family",
}


def producer(prompt_version: str) -> EpisodeReadingProducer:
    return EpisodeReadingProducer(
        model_id="qwen3-vl-30b",
        prompt_version=prompt_version,
        schema_version="episode-schema-v1",
        annotation_renderer_version="annotation-line-v1",
        annotation_versions=("description:student-v1",),
    )


def projections():
    prepared = prepare_editorial_source(
        EditorialSelectionRequest(scope=SourceScope()),
        EditorialDependencies(
            source_fetcher=lambda _scope: (
                make_asset("cake", file_created_at=NOON),
                make_asset("candles", file_created_at=NOON + timedelta(minutes=5)),
            )
        ),
    )
    return project_episode_groups(prepared, ("candles",))


def reader(store, requester) -> CachedTextEpisodeReader:
    return CachedTextEpisodeReader(
        store=store,
        producer=producer(TEXT_EPISODE_PROMPT_VERSION),
        annotations=_AnnotationLines(dict(LINES)),
        requester=requester,
        served_by=producer(EARLIER_EPISODE_PROMPT_VERSION),
    )


def test_a_reading_asks_for_no_rejects_and_banks_the_answer(
    tmp_path: Path,
) -> None:
    asked: list[str] = []

    def requester(prompt: str) -> str:
        asked.append(prompt)
        return """{"schema_version": "episode-reading-text-v1", "episodes": [{
            "episode": 1,
            "what_happened": "A family birthday with a cake and candles.",
            "representatives": [{"asset": 2, "reason": "the candles"}],
            "notable_moments": [{"asset": 2, "reason": "the first birthday candles"}]}]}"""

    result = reader(EpisodeReadingStore(annotation_store()), requester).read(projections())

    assert len(asked) == 1
    assert "cull" not in asked[0].casefold()
    assert "one to three" not in asked[0]
    reading = result.episodes[0].reading
    assert reading is not None
    assert reading.what_happened == "A family birthday with a cake and candles."
    assert reading.notable_moments == (
        EpisodeRepresentative("candles", "the first birthday candles"),
    )


def test_a_reading_banked_by_the_earlier_question_answers_this_one(tmp_path: Path) -> None:
    """A library that was read before the rejects went is not read again."""
    group = projections()[0].group
    earlier = BankedEpisodeReading(
        identity=EpisodeReadingIdentity.from_annotations(
            group_id=group.group_id,
            producer_key=producer(EARLIER_EPISODE_PROMPT_VERSION).key(),
            annotation_lines=LINES,
        ),
        full_asset_ids=group.candidate_ids,
        what_happened="A family birthday.",
        representatives=(EpisodeRepresentative("cake", "the cake"),),
        notable_moments=(EpisodeRepresentative("candles", "the first candles"),),
    )
    store = EpisodeReadingStore(annotation_store())
    store.remember((earlier,))

    def forbidden(_prompt: str) -> str:
        raise AssertionError("the earlier reading already answers this")

    result = reader(store, forbidden).read(projections())

    assert result.actual_calls == 0
    assert result.episodes[0].reading == earlier
    assert result.episodes[0].cache_hit is True


def test_the_earlier_question_keeps_the_name_its_readings_were_banked_under() -> None:
    assert EARLIER_EPISODE_PROMPT_VERSION == "episode-prompt-v5-slim/085885483c817de4"
    assert TEXT_EPISODE_PROMPT_VERSION == "episode-prompt-v5-slim-lean/79fa3097fb6421a5"
