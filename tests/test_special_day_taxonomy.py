"""A model that cannot answer is not a verdict. A bug in our code is not a model.

The fail-open catch is load-bearing: an unreachable reader must not drop every event. But it
swallowed our own mistakes too: a keyword argument that did not match a callee's signature came
back as a quiet "nothing to name", and in a real scan that shape means zero events found, for
every day, with nothing in the log to say why.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from immich_memories.analysis.special_days.event_title import EventTitle, ReaderFailed


def _asset(hour: int = 10) -> SimpleNamespace:
    return SimpleNamespace(
        id=f"a-{hour}",
        file_created_at=datetime(2021, 4, 4, hour, tzinfo=UTC),
        exif_info=SimpleNamespace(city="Someplace", country="Belgium"),
        people=[],
    )


def test_a_bug_in_our_own_code_stops_the_scan_loudly() -> None:
    """The exact incident: a signature mismatch read as an answer."""
    # WHY: the ask path is the boundary; here our own call into it is wrong.
    with (
        patch(
            "immich_memories.analysis.special_days.event_title._ask",
            side_effect=TypeError("_capture() got an unexpected keyword argument 'thinking'"),
        ),
        pytest.raises(TypeError, match="unexpected keyword argument"),
    ):
        EventTitle(SimpleNamespace(), None)([_asset()])


def test_a_model_that_cannot_be_reached_leaves_the_event_unnamed_not_dropped() -> None:
    # WHY: the LLM server is the external boundary; here it is unreachable.
    with (
        patch(
            "immich_memories.analysis.special_days.event_title._ask",
            side_effect=OSError("no route to host"),
        ),
        pytest.raises(ReaderFailed, match="OSError"),
    ):
        EventTitle(SimpleNamespace(), None)([_asset()])


def test_the_bug_is_logged_before_it_is_raised(caplog) -> None:
    """Loud in the log as well as loud in the traceback: an upstream catch
    somewhere later must not be able to erase the diagnosis."""
    import logging

    # WHY: the ask path is the boundary; here our own call into it is wrong.
    with (
        patch(
            "immich_memories.analysis.special_days.event_title._ask", side_effect=TypeError("boom")
        ),
        caplog.at_level(logging.ERROR),
        pytest.raises(TypeError),
    ):
        EventTitle(SimpleNamespace(), None)([_asset()])

    assert any(record.levelno >= logging.ERROR for record in caplog.records)
