"""An episode reading that quotes a sign in its one line is read, not refused.

`what_happened` must be one line; a quotation mark inside that line, straight or curly, is
how a reader repeats what a sign or a cake says. A real second line or an empty answer is
still refused. A refusal filed by the older check, which refused any straight quote, is
asked once more; every other banked refusal and reading stays as it is.
"""

from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from immich_memories.analysis.judgments.strict_json import bounded_model_text
from immich_memories.db.tables import editorial_episode_refusals
from immich_memories.store.episode_readings import EpisodeReadingStore
from tests.annotation_rows import annotation_store
from tests.test_episode_refusal_shapes import _reader

QUOTED = 'A sign reads "well done" by the door.'


def _answer(what_happened: str) -> str:
    return json.dumps(
        {
            "schema_version": "episode-reading-text-v1",
            "episodes": [
                {
                    "episode": 1,
                    "what_happened": what_happened,
                    "representatives": [{"asset": 1, "reason": "A child on the slide"}],
                    "notable_moments": [],
                }
            ],
        }
    )


@pytest.mark.parametrize(
    "what_happened",
    [QUOTED, "A sign reads “well done” by the door.", "A cake that says 'six'."],
    ids=["straight quotes", "curly quotes", "single quotes"],
)
def test_a_one_line_reading_that_quotes_a_sign_is_read(what_happened):
    prompts: list[str] = []
    reader, projections = _reader(
        lambda prompt: (prompts.append(prompt), _answer(what_happened))[1]
    )

    result = reader.read(projections)

    assert result.episodes[0].reading is not None
    assert result.episodes[0].reading.what_happened == what_happened
    assert len(prompts) == 1


@pytest.mark.parametrize(
    "what_happened",
    ["A day at the park.\nThen home.", "", "   "],
    ids=["two lines", "empty", "blank"],
)
def test_a_reading_on_two_lines_or_none_is_still_refused(what_happened):
    store = annotation_store()
    reader, projections = _reader(
        lambda _prompt: _answer(what_happened), EpisodeReadingStore(store)
    )

    result = reader.read(projections)

    assert result.episodes[0].reading is None
    with store.connect() as connection:
        reason = connection.execute(sa.select(editorial_episode_refusals.c.reason)).scalar_one()
    assert "its what_happened was missing, blank or more than one line" in reason


def test_a_refusal_the_older_check_filed_over_a_quote_is_asked_once_more():
    store = annotation_store()
    # The refusal the older check filed for this exact question, keyed as it was then.
    refusing, projections = _reader(
        lambda _prompt: _answer("Two\nlines"), EpisodeReadingStore(store)
    )
    refusing.read(projections)
    with store.begin() as connection:
        connection.execute(
            sa.update(editorial_episode_refusals).values(
                reason="text episode response was missing or invalid "
                "(its what_happened was missing or not one plain line); full membership retained"
            )
        )

    prompts: list[str] = []
    reader, _ = _reader(
        lambda prompt: (prompts.append(prompt), _answer(QUOTED))[1], EpisodeReadingStore(store)
    )
    result = reader.read(projections)

    assert result.episodes[0].reading is not None
    assert result.episodes[0].reading.what_happened == QUOTED
    assert len(prompts) == 1


def test_a_refusal_filed_by_the_current_check_is_not_asked_again():
    store = annotation_store()
    refusing, projections = _reader(
        lambda _prompt: _answer("Two\nlines"), EpisodeReadingStore(store)
    )
    refusing.read(projections)

    prompts: list[str] = []
    reader, _ = _reader(
        lambda prompt: (prompts.append(prompt), _answer(QUOTED))[1], EpisodeReadingStore(store)
    )
    result = reader.read(projections)

    assert result.episodes[0].reading is None
    assert prompts == []


def test_a_re_asked_question_refused_again_files_its_new_reason():
    store = annotation_store()
    refusing, projections = _reader(
        lambda _prompt: _answer("Two\nlines"), EpisodeReadingStore(store)
    )
    refusing.read(projections)
    with store.begin() as connection:
        connection.execute(
            sa.update(editorial_episode_refusals).values(
                reason="text episode response was missing or invalid "
                "(its what_happened was missing or not one plain line); full membership retained"
            )
        )

    again, _ = _reader(lambda _prompt: _answer(""), EpisodeReadingStore(store))
    again.read(projections)

    with store.connect() as connection:
        reason = connection.execute(sa.select(editorial_episode_refusals.c.reason)).scalar_one()
    assert "missing, blank or more than one line" in reason


def test_other_model_prose_still_refuses_a_straight_quote():
    """Only the episode line was measured quoting signs; subtitles and reasons stay strict."""
    assert bounded_model_text(QUOTED, max_chars=200) is None
    assert bounded_model_text(QUOTED, max_chars=200, quotes=True) == QUOTED
    assert bounded_model_text('A "sign"\\n', max_chars=200, quotes=True) is None
