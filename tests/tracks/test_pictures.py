"""Where on the route a picture belongs: by a time to trust or by its place, else nowhere."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from immich_memories.tracks.clocks import PictureFix, Pictures
from immich_memories.tracks.events import EventShot
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.matching import match_tracks
from immich_memories.tracks.pictures import (
    Confidence,
    PlacedBy,
    When,
    is_placed,
    most_telling_first,
    pictures_on,
)
from immich_memories.tracks.reading import read_track
from tests.tracks.outings import OFFICIAL, PHONE, film, keep, loop, out, photos
from tests.tracks.synthetic import Fix, gpx, north

RUN = out(20, kmh=10)
LOOP = loop(20, kmh=10)


def placed(fixes: list[Fix], pictures, captions=None, *, event=True):
    """The pictures on the route, by asset id."""
    line = read_track(gpx(fixes, sport="running"))[1][0].line
    found = pictures_on(
        line,
        Pictures(pictures),
        captions or {},
        event=event,
        own=lambda fix: fix.camera == PHONE,
    )
    return {picture.asset_id: picture for picture in found}


def one(fixes, share: float, **more):
    """One picture taken that far along."""
    at = fixes[round(share * (len(fixes) - 1))]
    return photos([at, at, at], 1, **more)[0]


def test_an_own_picture_goes_by_time_checked_by_place():
    picture = one(RUN, 0.25)

    found = placed(RUN, [picture])[picture.asset_id]

    assert found.share == pytest.approx(0.25, abs=0.01)
    assert (found.when, found.confidence, found.placed_by) == (
        When.ON_THE_WAY,
        Confidence.SURE,
        PlacedBy.TIME_AND_PLACE,
    )


def test_an_own_picture_without_a_place_gets_it_from_its_time():
    known, unplaced = one(RUN, 0.25), one(RUN, 0.5, name="bare", placed=False)

    found = placed(RUN, [known, unplaced])[unplaced.asset_id]

    assert found.share == pytest.approx(0.5, abs=0.01)
    assert (found.confidence, found.placed_by) == (Confidence.LIKELY, PlacedBy.TIME)


def test_an_own_picture_taken_elsewhere_meanwhile_stays_off():
    away = replace(one(RUN, 0.5, name="away"), position=(north(-60_000), RUN[0].lon))

    assert away.asset_id not in placed(RUN, [one(RUN, 0.25), away])
    bare = one(RUN, 0.5, name="bare", placed=False)
    assert placed(RUN, [away, bare]) == {}


def test_own_pictures_before_and_after_sit_at_the_ends():
    before, after = one(RUN, 0, late=-1800), one(RUN, 1, late=1800)

    found = placed(RUN, [before, one(RUN, 0.5, name="mid"), after])

    assert (found[before.asset_id].when, found[before.asset_id].share) == (When.BEFORE, 0.0)
    assert (found[after.asset_id].when, found[after.asset_id].share) == (When.AFTER, 1.0)


@pytest.mark.parametrize("late", [3 * 3600.0, -1.2 * 3600, 4.5 * 3600])
def test_an_official_picture_stamped_hours_off_goes_where_it_was_taken(late):
    picture = one(RUN, 0.3, camera=OFFICIAL, late=late)

    found = placed(RUN, [picture])[picture.asset_id]

    assert found.share == pytest.approx(0.3, abs=0.01)
    assert (found.when, found.placed_by) == (When.ON_THE_WAY, PlacedBy.PLACE)
    assert found.taken == picture.taken


def test_a_batch_with_one_minute_goes_by_place():
    stamp = RUN[len(RUN) // 2].time.timestamp()
    batch = [
        replace(one(RUN, share, name=str(share), camera=None), taken=stamp)
        for share in (0.2, 0.5, 0.8)
    ]

    found = placed(RUN, batch)

    assert [round(found[fix.asset_id].share, 1) for fix in batch] == [0.2, 0.5, 0.8]
    assert {picture.placed_by for picture in found.values()} == {PlacedBy.PLACE}


def test_an_official_picture_that_agrees_is_likely_never_sure():
    picture = one(RUN, 0.6, camera=OFFICIAL)

    assert placed(RUN, [picture])[picture.asset_id].confidence is Confidence.LIKELY


def test_a_place_the_route_passes_twice_says_nothing():
    """Out and back on one road, stamped after the finish."""
    picture = one(LOOP, 0.2, camera=OFFICIAL, late=4 * 3600)

    assert placed(LOOP, [picture]) == {}


@pytest.mark.parametrize("late", [0, 3600, 4 * 3600])
def test_without_a_place_an_official_picture_stays_off(late):
    picture = one(RUN, 0.4, camera=OFFICIAL, placed=False, late=late)

    assert placed(RUN, [picture], {picture.asset_id: "A runner with a medal"}) == {}


def test_pictures_received_in_a_chat_stay_off():
    chat = photos(RUN[-6:], 40, name="chat", camera=None, placed=False)

    assert set(placed(RUN, [one(RUN, 0.5), *chat])) == {one(RUN, 0.5).asset_id}


@pytest.mark.parametrize(
    ("caption", "when", "share"),
    [
        ("Runners at the start line", When.ON_THE_WAY, 0.0),
        ("A runner crossing the finish line", When.ON_THE_WAY, 1.0),
        ("A runner with a medal", When.AFTER, 1.0),
        ("A runner on a street", None, None),
    ],
)
def test_start_and_finish_in_one_place_are_told_apart_by_what_is_seen(caption, when, share):
    picture = one(LOOP, 0, camera=OFFICIAL, late=5 * 3600)

    found = placed(LOOP, [picture], {picture.asset_id: caption}).get(picture.asset_id)

    assert (found and found.when) == when
    assert found is None or found.share == pytest.approx(share, abs=0.02)


def test_a_medal_in_the_middle_of_the_course_is_not_placed():
    picture = one(RUN, 0.4, camera=OFFICIAL, late=3 * 3600)

    assert placed(RUN, [picture], {picture.asset_id: "A runner with a medal"}) == {}


def test_the_person_comes_first_then_what_only_an_event_has():
    said = {
        "finish": "A runner crossing the finish line",
        "medal": "A runner with a medal",
        "start": "People at the start line",
        "number": "A person with a race number",
        "street": "A street",
    }
    pictures = {
        name: replace(one(RUN, 0.1 * n + 0.2, name=name), asset_id=name)
        for n, name in enumerate(said)
    }
    pictures["me"] = replace(one(RUN, 0.9, name="me", person=True), asset_id="me")

    found = most_telling_first(placed(RUN, list(pictures.values()), said).values())

    assert [picture.asset_id for picture in found] == [
        "me",
        "start",
        "number",
        "finish",
        "medal",
        "street",
    ]
    assert found[1].shows is EventShot.START


@pytest.mark.parametrize(("moved", "known"), [(0.0, True), (3.0, False)])
def test_a_picture_of_a_break_stands_where_the_recording_stopped(tmp_path, moved, known):
    """Stopped for lunch and started again there, in a file of its own. A recording that goes on
    somewhere else doesn't say where the picture was taken."""
    tracks = TrackLibrary(tmp_path / "tracks")
    tracks.ensure_folder()
    morning = out(12, kmh=10)
    afternoon = out(12, kmh=10, at_km=12 + moved, hour=2)
    keep(tracks, "morning", morning, "running")
    keep(tracks, "afternoon", afternoon, "running")
    lunch = one(morning, 1, name="lunch", late=20 * 60)

    routes, _ = match_tracks(
        tracks, film([*photos(morning, 20), *photos(afternoon, 20, name="later"), lunch])
    )

    places = [
        day.place_of(picture)
        for day in routes.days
        for picture in (*day.pictures, *day.others)
        if picture.asset_id == lunch.asset_id
    ]
    if known:
        assert places == [pytest.approx((morning[-1].lat, morning[-1].lon), abs=1e-3)]
    else:
        assert not any(places)


def test_a_picture_knows_its_place_on_the_drawn_route(tmp_path):
    tracks = TrackLibrary(tmp_path / "tracks")
    tracks.ensure_folder()
    keep(tracks, "event", RUN, "running")
    official = photos(RUN, 12, camera=OFFICIAL, person=True, late=1.8 * 3600)
    mine = photos(RUN, 3, name="mine")
    before = one(RUN, 0, name="before", late=-timedelta(minutes=30).total_seconds())

    (day,) = match_tracks(tracks, film([*official, *mine, before]))[0].days

    assert len(day.pictures) == 16
    assert day.pictures[0].with_person
    by_id = {picture.asset_id: picture for picture in day.pictures}
    for fix in official[1:-1]:
        latitude, longitude = day.place_of(by_id[fix.asset_id])
        assert (latitude, longitude) == pytest.approx(fix.position, abs=1e-3)
    assert day.place_of(by_id[before.asset_id])[0] == pytest.approx(north(0), abs=1e-3)


@pytest.mark.parametrize(
    ("zoned", "camera", "minutes", "is_there"),
    [
        (True, None, 60, True),
        (True, PHONE, 60, True),
        # A time alone may be that of an upload, and another phone may have been at home.
        (False, None, 60, False),
        (True, "Another phone", 60, False),
        (True, None, -60, False),
    ],
)
def test_a_known_zone_places_a_picture_that_has_only_a_time(zoned, camera, minutes, is_there):
    taken = RUN[0].time.timestamp() + 60 * minutes
    found = placed(RUN, [PictureFix("clip", taken, 7200, None, camera, zoned=zoned)])

    on_the_way = [p for p in found.values() if p.when is When.ON_THE_WAY]
    assert [(p.at, is_placed(p)) for p in on_the_way] == ([(taken, True)] if is_there else [])
