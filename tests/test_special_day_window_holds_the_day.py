"""A window has to hold the day it is a window on.

Measured on one real catalogue: a long occasion over 21 active hours and 379 pictures
carried a five-hour window holding 24 of them, so the film was cut from 6 % of
the day and refused for insufficient material. A twelve-hour day of 114
pictures carried a forty-minute window.

The discriminant is not how much clock time a window spans. The track day
#670 was built for spends 2.3 hours of a 10.6-hour day in one place, and that
window still holds about 92 % of the day's pictures. What separates the two is
the share of the day inside the window.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from immich_memories.analysis.special_days.detection import window_that_holds_the_day
from immich_memories.automation.catalogue import record_for, scope_window
from immich_memories.automation.special_day_scan import DiscoveredDay, scan_year


def _shot(at: datetime) -> SimpleNamespace:
    return SimpleNamespace(
        id=at.isoformat(),
        file_created_at=at,
        exif_info=SimpleNamespace(
            city="Someplace", country="Belgium", latitude=None, longitude=None
        ),
        people=[],
        llm_description="people in a room",
    )


def _a_long_day() -> list[SimpleNamespace]:
    """Twenty-one hours of pictures, every twenty minutes."""
    start = datetime(2024, 2, 7, 1, 0, tzinfo=UTC)
    return [_shot(start + timedelta(minutes=20) * n) for n in range(63)]


def test_a_window_holding_a_sliver_of_the_day_is_not_the_day() -> None:
    """The exact shape reported: five hours of a twenty-one-hour day."""
    day = _a_long_day()
    sliver = (datetime(2024, 2, 7, 1, 53, tzinfo=UTC), datetime(2024, 2, 7, 6, 59, tzinfo=UTC))

    assert window_that_holds_the_day(sliver, day) is None


def test_a_window_that_holds_the_day_is_kept() -> None:
    """The track day: narrow in clock time, nearly the whole day in pictures."""
    day = _a_long_day()
    most = (day[3].file_created_at, day[-2].file_created_at)

    assert window_that_holds_the_day(most, day) == most


def test_the_row_says_how_much_of_the_day_its_window_holds(monkeypatch) -> None:
    """A reader has to be able to see why a window was kept without re-fetching the day."""
    from tests.test_special_day_occasions import _HOME, _LLM, _a_race

    # WHY: the event title is the live model call; the row's counts are the subject.
    monkeypatch.setattr(
        "immich_memories.analysis.special_days.event_title._ask",
        lambda *_a, **_k: '{"event": "yes", "title": "A race"}',
    )
    race = _a_race(date(2021, 5, 8))

    (entry,) = scan_year(race, llm_config=_LLM, home=_HOME)
    row = record_for(entry)

    assert (row["window_photos"], row["photos"]) == (21, 24)


@pytest.mark.parametrize(
    ("window_photos", "kept"),
    [(24, False), (200, True)],
)
def test_a_row_written_before_the_rule_keeps_its_window_until_it_is_rebuilt(
    window_photos: int, kept: bool
) -> None:
    """The count is what the rule reads, and rows without one are not second-guessed."""
    window = (datetime(2024, 2, 7, 1, 53, tzinfo=UTC), datetime(2024, 2, 7, 6, 59, tzinfo=UTC))
    stamped = DiscoveredDay(
        day=date(2024, 2, 7),
        title="A long night",
        subtitle="",
        what="a long occasion",
        photos=379,
        window=window,
        window_photos=window_photos,
    )
    unstamped = DiscoveredDay(
        day=date(2024, 2, 7),
        title="A long night",
        subtitle="",
        what="a long occasion",
        photos=379,
        window=window,
    )

    assert (scope_window(stamped) == window) is kept
    assert scope_window(unstamped) == window


def test_an_events_stretch_is_its_films_scope_however_little_of_the_day_it_holds() -> None:
    """#2772: a special day's film is the stretch the event happened in, and nothing else.

    The scan picks that stretch itself (the reader called it an event, and a film of it
    can run), so a party at the end of a day spent mostly elsewhere is cut from the party.
    """
    from immich_memories.analysis.special_days.occasion import Occasion

    party = (datetime(2024, 2, 7, 18, 0, tzinfo=UTC), datetime(2024, 2, 7, 20, 40, tzinfo=UTC))
    entry = DiscoveredDay(
        day=date(2024, 2, 7),
        title="Fête d'anniversaire",
        subtitle="",
        what="",
        photos=56,
        window=party,
        window_photos=9,
        occasion=Occasion("event", window=party),
    )

    assert scope_window(entry) == party
