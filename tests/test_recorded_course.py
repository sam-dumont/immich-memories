"""Similar recordings alone cannot identify another edition of a race."""

from datetime import datetime

import pytest

from immich_memories.analysis.events.recognise import Group, recognise
from immich_memories.analysis.events.records import Event, keep_event
from immich_memories.db import StoreLocation, open_store

DAY = datetime(2031, 6, 8, 9)
POINT = (28.0, 66.0)


@pytest.fixture
def store(tmp_path):
    return open_store(location=StoreLocation(url=f"sqlite:///{tmp_path / 'film.db'}"))


def _race(store):
    previous = DAY.replace(year=2030)
    keep_event(
        store,
        Event(
            previous,
            previous,
            name="Dune Trail",
            status="proven",
            source="signs",
            place=POINT,
            asked_about={"sport": "running", "metres": 10000},
        ),
    )


@pytest.mark.parametrize("metres,point", [(8000, POINT), (12500, (28.027, 66.0)), (10000, POINT)])
def test_a_training_run_near_last_years_race_stays_unnamed(store, metres, point):
    _race(store)
    run = Group(("run",), (DAY, DAY), (), (), place=point, sport="running", metres=metres)
    assert recognise(store, run, None, None).shown is None


@pytest.mark.parametrize(
    "line,expected",
    [("START", "Dune Trail"), ("DUNE", "Dune Trail"), ("SILVER BANK", None), ("", None)],
)
def test_a_later_edition_still_needs_evidence_in_the_saved_run(store, line, expected):
    from immich_memories.analysis.events.recognise import revisit_recording
    from immich_memories.analysis.events.records import events_by_picture
    from immich_memories.analysis.events.signs import SignPicture

    sign = SignPicture("run", DAY, (line,))
    run = Group(("run",), (DAY, DAY), (sign,), (), place=POINT, sport="running", metres=10000)
    assert recognise(store, run, None, None).shown is None
    _race(store)
    known = events_by_picture(store, ["run"])["run"]
    revisited = revisit_recording(store, known)
    assert revisited is not None and revisited.shown == expected


@pytest.mark.parametrize(
    "caption,expected",
    [
        ("A group of runners in the street", "Dune Trail · 2031"),
        ("A crowd of cyclists on the road", None),
        ("A lone runner in the street", None),
    ],
)
def test_a_crowd_must_be_doing_the_recorded_sport(store, caption, expected):
    from types import SimpleNamespace

    from immich_memories.analysis.events.film import event_of_film
    from immich_memories.analysis.events.recording import Recording
    from immich_memories.config.loader import Config
    from tests.store.test_event_names import captioned, immich_with, picture

    _race(store)
    photos = [picture(str(i), i * 10, start=DAY, at=POINT) for i in range(6)]
    ids = frozenset(p.id for p in photos)
    captioned(store, caption, *ids)
    title = event_of_film(
        [SimpleNamespace(asset=p) for p in photos],
        [],
        config=Config(),
        client=immich_with(),
        store=store,
        recording=Recording("running", DAY, 10000, ids, None),
    )
    assert title == expected
