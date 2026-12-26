"""What makes an outing an event, a race most often, and what never does."""

from __future__ import annotations

import pytest

from immich_memories.tracks.cameras import HouseholdCameras
from immich_memories.tracks.clocks import PictureFix
from immich_memories.tracks.events import EventDistance, EventEvidence, EventShot, event_shot
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.matching import match_tracks
from immich_memories.tracks.outings import Special
from immich_memories.tracks.routes import Role
from tests.tracks.outings import OFFICIAL, days, film, keep, loop, out, photos

NUMBERS = "A person wearing a race bib runs down a street."
PARK = "People walk in a park."


@pytest.fixture
def tracks(tmp_path) -> TrackLibrary:
    library = TrackLibrary(tmp_path / "tracks")
    library.ensure_folder()
    return library


def described(pictures, said=PARK) -> dict[str, str]:
    return {picture.asset_id: said for picture in pictures}


def event_in(tracks, fixes, pictures, captions=None, *, sport="running"):
    """The event a film of that day finds, None without one; and the tally."""
    keep(tracks, "event", fixes, sport)
    routes, tally = match_tracks(tracks, film(pictures, captions=captions))
    return next((day.event for day in routes.days), None), tally


# --- Captions ---


@pytest.mark.parametrize(
    ("km", "distance"),
    [
        (5.05, EventDistance.FIVE_KM),
        (10.2, EventDistance.TEN_KM),
        (16.4, EventDistance.TEN_MILES),
        (20.4, EventDistance.TWENTY_KM),
        (21.05, EventDistance.HALF_MARATHON),
        (21.6, EventDistance.HALF_MARATHON),
        (42.9, EventDistance.MARATHON),
        (13.0, None),
        (50.0, None),
    ],
)
def test_the_pictures_show_an_event_and_the_distance_names_it(tracks, km, distance):
    run = out(km, kmh=10)
    taken = photos(run, 12)

    event, _ = event_in(tracks, run, taken, described(taken, NUMBERS))

    assert (event.distance, event.evidence) == (distance, EventEvidence.CAPTIONS)


@pytest.mark.parametrize(
    ("showing", "others", "is_event"),
    [(0, 30, False), (9, 0, False), (10, 0, True), (11, 130, False), (15, 300, True)],
)
def test_enough_of_the_pictures_have_to_show_it(tracks, showing, others, is_event):
    run = out(42.4, kmh=10)
    seen, rest = photos(run, showing), photos(run, others, name="rest")

    event, _ = event_in(tracks, run, seen + rest, described(seen, NUMBERS) | described(rest))

    assert (event is not None) is is_event


def test_a_baby_in_a_bib_is_no_event(tracks):
    run = out(10, kmh=10)
    taken = photos(run, 30)
    said = described(taken, "A baby in a bib finishing a meal next to a race car.")

    assert event_in(tracks, run, taken, said)[0] is None


def test_a_short_ride_past_an_event_is_a_spectators(tracks):
    ride = out(9, kmh=15)
    taken = photos(ride, 40)

    assert event_in(tracks, ride, taken, described(taken, NUMBERS), sport="cycling")[0] is None


def test_a_ride_has_no_distance_name(tracks):
    ride = out(42.4, kmh=25)
    taken = photos(ride, 12)

    event, _ = event_in(tracks, ride, taken, described(taken, NUMBERS), sport="cycling")

    assert event is not None and event.distance is None


def test_pictures_nobody_described_leave_it_unknown(tracks):
    run = out(21.1, kmh=10)
    taken = photos(run, 30)

    event, tally = event_in(tracks, run, taken)
    assert (event, tally.event_unknown) == (None, 1)

    _, tally = match_tracks(tracks, film(taken, captions=described(taken)))
    assert tally.event_unknown == 0


# --- Somebody else's cameras ---


def test_a_photographers_pictures_and_the_person_are_enough_without_captions(tracks):
    run = out(21.1, kmh=10)
    official = photos(run, 10, camera=OFFICIAL, person=True)

    event, _ = event_in(tracks, run, official)

    assert (event.distance, event.evidence) == (
        EventDistance.HALF_MARATHON,
        EventEvidence.PHOTOGRAPHERS,
    )


def test_official_pictures_without_a_camera_name_count_by_their_place(tracks):
    """Exported with one time for all of them, hours of running in a single minute."""
    run = out(21.1, kmh=10)
    by_place = photos(run, 12, camera=None, person=True)
    batch = [
        type(fix)(fix.asset_id, run[-1].time.timestamp() + 1800, 0, fix.position, None, True)
        for fix in by_place
    ]
    keep_clock = photos(run, 1, name="mine")

    event, _ = event_in(tracks, run, [*batch, *keep_clock])

    assert event is not None and event.evidence is EventEvidence.PHOTOGRAPHERS


@pytest.mark.parametrize("official", [9, 0])
def test_fewer_than_ten_are_not(tracks, official):
    run = out(21.1, kmh=10)
    taken = photos(run, official, camera=OFFICIAL, person=True) + photos(run, 25, name="mine")

    assert event_in(tracks, run, taken)[0] is None


@pytest.mark.parametrize(("tied", "is_event"), [(6, True), (5, False)])
def test_some_of_the_ten_have_to_be_tied_to_the_outing_by_time_or_place(tracks, tied, is_event):
    """Organisers hand out pictures with no camera, no place and the time of the export."""
    run = out(21.1, kmh=10)
    solid = photos(run, tied, camera=OFFICIAL, person=True)
    loose = photos(run, 10 - tied, name="loose", camera=None, placed=False, person=True)

    event, _ = event_in(tracks, run, solid + loose)

    assert (event is not None) is is_event


def test_a_batch_exported_in_one_minute_is_not_tied_by_its_time(tracks):
    """Forty pictures of one minute, two of an hour: the minute is an export's."""
    run = out(21.1, kmh=10)
    batch = [
        PictureFix(f"batch-{n}", run[40].time.timestamp() + n, 0, None, OFFICIAL, True)
        for n in range(40)
    ]

    assert event_in(tracks, run, batch + photos(run, 1))[0] is None


@pytest.mark.parametrize(("person", "is_event"), [(True, True), (False, False)])
def test_a_race_track_is_a_sign_only_with_the_person_on_the_outing(tracks, person, is_event):
    ride = out(80, kmh=30)
    seen = photos(ride, 11, name="track")
    own = photos(ride, 1, name="own", person=person)
    said = described(seen, "Cyclists ride around a race track.") | described(own)

    assert (event_in(tracks, ride, seen + own, said, sport="cycling")[0] is not None) is is_event


def test_a_friends_album_without_the_person_is_no_event(tracks):
    run = out(21.1, kmh=10)
    album = photos(run, 40, camera=OFFICIAL)

    assert event_in(tracks, run, album, described(album, "Two cyclists on a road."))[0] is None


def test_a_friends_pictures_of_something_else_do_not_count(tracks):
    run = out(21.1, kmh=10)
    album = photos(run, 40, camera=OFFICIAL)
    me = photos(run, 1, name="mine", person=True)

    assert event_in(tracks, run, album + me, described(album, "A cartoon of a cat."))[0] is None


def test_pictures_received_in_a_chat_prove_nothing(tracks):
    """Somebody else's ride, forwarded in the last minutes of this one: no camera, no place."""
    ride = out(60, kmh=25)
    chat = photos(ride[-6:], 40, name="chat", camera=None, placed=False, person=True)
    mine = photos(ride, 30, name="mine", person=True)

    event, tally = event_in(
        tracks, ride, chat + mine, described(chat, NUMBERS) | described(mine), sport="cycling"
    )

    assert event is None
    assert tally.not_used == {"ordinary_outing": 1}


def test_a_camera_is_the_households_by_days_and_asked_once():
    asked = []

    def days_used(camera, enough):
        asked.append(camera)
        return {"ours": enough, "theirs": 1}[camera]

    cameras = HouseholdCameras(days_used)

    assert [cameras.is_foreign(c) for c in ("ours", "theirs", None, "theirs")] == [
        False,
        True,
        True,
        True,
    ]
    assert asked == ["ours", "theirs"]


def test_when_the_library_cant_say_nobody_is_a_photographer(caplog):
    def broken(camera, enough):
        raise OSError("http://private-host")

    cameras = HouseholdCameras(broken)

    assert not cameras.is_foreign("any") and not cameras.is_foreign("other")
    assert "OSError" in caplog.text and "private-host" not in caplog.text


# --- What an event is to a trip ---


def stay(tracks, *, length: int):
    """An event on the second day, and a longer walk with more pictures on the first."""
    run, walk = out(10.1, day=2, kmh=10), loop(22, day=1, at_km=40)
    keep(tracks, "event", run, "running")
    keep(tracks, "walk", walk)
    numbers, others = photos(run, 12), photos(walk, 80)
    last = photos(out(1, day=length, hour=14), 3, name="last", placed=False)
    captions = described(numbers, NUMBERS) | described(others)
    return match_tracks(
        tracks,
        film([*numbers, *others, *last], window=days(length), trip=True, captions=captions),
    )


@pytest.mark.parametrize("length", [2, 3])
def test_a_short_stay_with_an_event_is_about_the_event(tracks, length):
    routes, tally = stay(tracks, length=length)

    assert routes.role is Role.CENTRE
    assert [day.day.day for day in routes.days] == [2]
    assert tally.not_used == {"others_stood_out_more": 1}


def test_in_a_longer_trip_it_is_a_highlight(tracks):
    routes, _ = stay(tracks, length=4)

    assert routes.role is Role.HIGHLIGHTS
    assert [day.day.day for day in routes.days] == [2]
    assert Special.EVENT in routes.days[0].special


def test_a_second_event_is_never_left_out_for_want_of_room(tracks):
    runs = [out(10.1, day=2, kmh=10), out(5.1, day=4, at_km=60, kmh=10)]
    taken = [photos(run, 12) for run in runs]
    for number, run in enumerate(runs):
        keep(tracks, str(number), run, "running")
    captions = described([*taken[0], *taken[1]], NUMBERS)

    routes, _ = match_tracks(
        tracks, film([*taken[0], *taken[1]], window=days(5), trip=True, captions=captions)
    )

    assert [day.day.day for day in routes.days] == [2, 4]


@pytest.mark.parametrize(
    ("caption", "shows"),
    [
        ("A smiling person with a medal around their neck at the finish line", EventShot.MEDAL),
        ("Runners cross under a finish arch", EventShot.FINISH),
        ("A person with a runner's number on their shirt", EventShot.START_NUMBER),
        ("People gathered at the starting line", EventShot.START),
        ("A marathon runs through a city", EventShot.COURSE),
        ("A baby wearing a bib eats", None),
        ("A child finishing a puzzle of a race car", None),
        ("People walk in a park", None),
    ],
)
def test_what_a_caption_says_of_an_event(caption, shows):
    assert event_shot(caption) is shows
