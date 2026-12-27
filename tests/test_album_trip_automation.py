"""Automation films one journey once, whether an album or the trip scan found it."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from immich_memories.automation import album_trips as module
from immich_memories.automation.album_detector import AlbumDetector
from immich_memories.automation.album_trips import (
    AlbumTrips,
    album_films,
    read_album_trips,
    without_doubles,
)
from immich_memories.automation.candidates import CandidateCategory, make_memory_key
from immich_memories.automation.event_detectors import TripDetector
from immich_memories.automation.generation_request import GenerationRequest
from tests.test_album_trip import AWAY, HOME, START, _config, _days

END = START + timedelta(days=8)
TODAY = END + timedelta(days=30)
SINCE = TODAY - timedelta(days=366)


def _row(album_id="a1", first=START, last=END, count=30, updated="u1") -> dict:
    return {
        "id": album_id,
        "albumName": "Our album",
        "assetCount": count,
        "startDate": f"{first}T09:00:00.000Z",
        "endDate": f"{last}T18:00:00.000Z",
        "updatedAt": updated,
    }


def _album_key(row: dict) -> str:
    first, last = (date.fromisoformat(row[k][:10]) for k in ("startDate", "endDate"))
    return make_memory_key("album", first, last, discriminator=f"{row['id']}:{row['assetCount']}")


@pytest.fixture
def reading(tmp_path):
    """Read albums of nine days away, counting each album asked of Immich."""
    asked: list[str] = []

    def run(rows, keys=(), *, due=("a1",), pictures=None, config=None) -> AlbumTrips:
        def read(row):
            asked.append(row["id"])
            return _days(START, 9, AWAY) if pictures is None else pictures

        return read_album_trips(
            rows,
            set(keys),
            (config or _config()).trips,
            due=set(due),
            since=SINCE,
            read=read,
            memo_path=tmp_path / "album-trips.json",
        )

    run.asked = asked
    return run


def _propose(rows, keys, trips, today=TODAY):
    return AlbumDetector().detect(rows, None, set(keys), today, include_shared=True, trips=trips)


def _trip_scan(keys, trips, today=TODAY):
    return TripDetector().detect(
        {}, [], set(keys), _config(), today, _days(START, 9, AWAY, each=3), None, trips
    )


def test_an_album_that_is_a_trip_is_proposed_as_one_under_the_albums_key(reading):
    (candidate,) = _propose([_row()], (), reading([_row()])).candidates

    assert (candidate.memory_type, candidate.category) == ("trip", CandidateCategory.TRIP)
    assert candidate.reason == "New album 'Our album', a 9-day trip, 30 pictures, never filmed"
    assert candidate.memory_key == _album_key(_row())
    argv = GenerationRequest.from_candidate(candidate, upload=False).to_argv()
    assert argv[argv.index("--from-album") + 1] == "a1"
    assert argv[argv.index("--memory-type") + 1] == "album"
    assert "--memory-category=trip" in argv
    assert "--year" not in argv


def test_an_album_that_is_no_trip_is_proposed_as_before(reading):
    trips = reading([_row()], pictures=_days(START, 9, HOME))

    (candidate,) = _propose([_row()], (), trips).candidates

    assert candidate.category is CandidateCategory.ALBUM
    assert candidate.reason == "New album 'Our album', 30 pictures, never filmed"


def test_a_trip_album_waits_a_week_after_the_trip_like_any_trip(reading):
    trips = reading([_row()])

    early = _propose([_row()], (), trips, END + timedelta(days=6))
    then = _propose([_row()], (), trips, END + timedelta(days=7))

    assert early.candidates == []
    assert "a trip waits 7 days" in early.notes[0]
    assert len(then.candidates) == 1


@pytest.mark.parametrize(
    "key",
    [
        f"trip:{START}:{END}:",
        f"trip:{START - timedelta(days=1)}T00:00:00:{END}T23:59:59:",
    ],
)
def test_a_trip_film_stands_for_the_album_of_that_trip(reading, key):
    detection = _propose([_row()], {key}, reading([_row()], {key}))

    assert detection.candidates == []
    assert "already shows the same days and pictures" in detection.notes[0]


def test_an_album_not_read_yet_is_judged_by_its_dates():
    trips = AlbumTrips(filmed_trips=((START, END),))

    assert _propose([_row()], (), trips).candidates == []


def test_a_home_album_of_the_same_days_is_no_double_of_the_trip(reading):
    key = f"trip:{START}:{END}:"

    trips = reading([_row()], {key}, pictures=_days(START, 9, HOME))

    assert len(_propose([_row()], {key}, trips).candidates) == 1


@pytest.mark.parametrize(
    "key",
    [
        _album_key(_row()),
        f"album:{START}T09:00:00+00:00:{END}T18:00:00+00:00:",
    ],
    ids=["automatic", "by hand"],
)
def test_an_album_film_already_made_stands_for_its_trip(reading, key):
    assert _trip_scan((), AlbumTrips()) != []

    assert _trip_scan({key}, reading([_row()], {key}, due=())) == []


def test_an_album_film_whose_album_is_gone_counts_by_its_dates(reading):
    trips = reading([], {_album_key(_row())}, due=())

    assert _trip_scan((), trips) == []


def test_a_filmed_album_that_was_no_trip_leaves_the_trip_to_film(reading):
    key = _album_key(_row())

    trips = reading([_row()], {key}, due=(), pictures=_days(START, 9, HOME))

    assert len(_trip_scan({key}, trips)) == 1


def test_an_album_and_a_trip_of_one_journey_leave_the_album(reading):
    album = _propose([_row()], (), reading([_row()])).candidates
    trip = _trip_scan((), AlbumTrips())

    assert without_doubles([*trip, *album]) == album
    assert without_doubles(trip) == trip


def test_an_album_is_read_once_until_it_changes(reading):
    reading([_row()])
    again = reading([_row()])
    assert reading.asked == ["a1"]
    assert again.by_album == {"a1": (START, END)}

    reading([_row(updated="u2")])
    assert reading.asked == ["a1", "a1"]


def test_a_night_reads_a_few_albums_newest_first_and_the_next_night_goes_on(reading, monkeypatch):
    monkeypatch.setattr(module, "MAX_READS", 2)
    rows = [_row(f"a{n}", last=END + timedelta(days=n)) for n in range(5)]
    due = [row["id"] for row in rows]

    first = reading(rows, due=due)
    second = reading(rows, due=due)

    assert reading.asked == ["a4", "a3", "a2", "a1"]
    assert set(first.by_album) == {"a4", "a3"}
    assert set(second.by_album) == {"a4", "a3", "a2", "a1"}


def test_an_old_filmed_album_is_not_read_and_nothing_is_without_a_home(reading):
    old = _row(first=SINCE - timedelta(days=30), last=SINCE - timedelta(days=20))

    reading([old], {_album_key(old)}, due=())
    without_home = reading([_row()], config=_config((0.0, 0.0)))

    assert reading.asked == []
    assert without_home == AlbumTrips()


def test_an_album_immich_cannot_read_costs_its_answer_only(tmp_path):
    def fail(_row):
        raise RuntimeError("no")

    trips = read_album_trips(
        [_row()],
        set(),
        _config().trips,
        due={"a1"},
        since=SINCE,
        read=fail,
        memo_path=tmp_path / "m.json",
    )

    assert trips.by_album == {}


def test_only_album_keys_are_album_films():
    assert album_films({_album_key(_row())})
    assert not album_films({f"trip:{START}:{END}:"})


def _reading_two(tmp_path, *, shared=1.0, home=HOME, config=None):
    """Album `a1` has its film; album `a2` holds `shared` of its pictures and others of its own."""
    filmed, again = _row(), _row("a2", first=START + timedelta(days=1), count=20)
    made = _days(START, 9, home, each=3)
    held = round(20 * shared)
    others = [
        asset.model_copy(update={"id": f"other-{n}"}) for n, asset in enumerate(made[: 20 - held])
    ]
    pictures = {"a1": made, "a2": [*made[:held], *others]}
    trips = read_album_trips(
        [filmed, again],
        {_album_key(filmed)},
        (config or _config()).trips,
        due={"a2"},
        since=SINCE,
        read=lambda row: pictures[row["id"]],
        memo_path=tmp_path / "m.json",
    )
    return _propose([filmed, again], {_album_key(filmed)}, trips), trips


@pytest.mark.parametrize("home", [HOME, AWAY], ids=["at home", "a trip"])
def test_the_same_days_and_pictures_under_another_album_name_are_not_filmed_twice(tmp_path, home):
    detection, _ = _reading_two(tmp_path, home=home)

    assert detection.candidates == []
    assert "already shows the same days and pictures" in detection.notes[0]


def test_another_album_of_the_same_weekend_with_its_own_pictures_is_proposed(tmp_path):
    detection, _ = _reading_two(tmp_path, shared=0.25)

    assert [c.extra_params["album_id"] for c in detection.candidates] == ["a2"]


def test_a_double_is_found_without_a_home_base(tmp_path):
    _, trips = _reading_two(tmp_path, config=_config((0.0, 0.0)))

    assert trips.doubles == {"a2"}


def test_a_double_is_named_in_the_notes_when_other_albums_are_proposed():
    trips = AlbumTrips(doubles=frozenset({"a1"}))

    detection = _propose([_row(), _row("a2")], (), trips)

    assert [c.extra_params["album_id"] for c in detection.candidates] == ["a2"]
    assert detection.notes == (
        "Left out 1 album(s): a film already shows the same days and pictures",
    )


def test_a_trip_found_again_a_day_longer_keeps_the_film_it_has():
    trips = AlbumTrips(filmed_trips=((START, END - timedelta(days=1)),))

    assert _trip_scan((), trips) == []
