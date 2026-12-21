"""The library fill resumes from what the store says is unprepared, on both backends (#3175).

No cursor is kept: a second night reads the same store and picks up the older pictures the
first one did not reach, and a film started meanwhile is seen through its run lease.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from immich_memories.automation.library_fill import FillEnd, LibraryFill, manual_work_running
from immich_memories.db import Store
from immich_memories.tracking.run_tracker import RunTracker
from tests.library_fill_fakes import (
    START,
    Clock,
    Preparation,
    immich,
    library,
    metadata_only,
    models_tier,
    picture,
    ports,
)


def _night(store: Store, pictures, *, hours: float):
    clock = Clock(START, per_pass=timedelta(hours=1))
    preparation = Preparation(store, clock)
    report = LibraryFill(
        immich(pictures),
        metadata_only(),
        store,
        deadline=START + timedelta(hours=hours),
        busy=lambda: manual_work_running(store, lambda: False),
        clock=clock,
        ports=ports(pictures, preparation),
    ).run()
    return preparation.asked, report


@pytest.mark.feature("prepare.library")
def test_a_second_night_resumes_where_the_first_stopped(store: Store):
    pictures = library({"2025-11": 150, "2025-12": 250, "2026-01": 120})

    first, stopped = _night(store, pictures, hours=1.5)
    second, done = _night(store, pictures, hours=8)

    # Night one: January's 120, then December's newest 200, before 1.5 h.
    assert first[:120] == [f"2026-01-{day:02d}" for day in range(119, -1, -1)]
    assert (stopped.ended, stopped.prepared, stopped.remaining) == (FillEnd.DEADLINE, 320, 200)
    assert second[0] == "2025-12-49"
    assert not set(first) & set(second)
    assert (done.ended, done.prepared, done.remaining) == (FillEnd.DONE, 200, 0)


def test_a_film_started_meanwhile_ends_the_night(store: Store):
    pictures = library({"2026-12": 3})
    tracker = RunTracker(store=store, capture_system=False)
    tracker.start_run(source="manual")
    try:
        asked, report = _night(store, pictures, hours=8)
    finally:
        tracker.release_run()

    assert (asked, report.ended) == ([], FillEnd.YIELDED)


def test_a_live_photo_clip_a_film_left_unread_is_read_the_next_night(store: Store):
    """#3204: the store, not the film, says the clip is owed; the night reads it once."""
    pictures = [picture("still-live", START - timedelta(days=3), clip="clip-live")]
    clock = Clock(START)
    Preparation(store, clock, reads_clips=False)(None, models_tier(), pictures)

    def night():
        preparation = Preparation(store, clock)
        report = LibraryFill(
            immich(pictures),
            models_tier(),
            store,
            deadline=START + timedelta(hours=4),
            busy=lambda: False,
            clock=clock,
            ports=ports(pictures, preparation),
        ).run()
        return preparation.asked, report

    first, read = night()
    second, idle = night()

    assert (first, read.prepared, read.remaining) == (["still-live"], 1, 0)
    assert (second, idle.prepared, idle.remaining) == ([], 0, 0)
