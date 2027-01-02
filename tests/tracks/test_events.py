"""What makes an outing an event, a race most often, and what never does."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from immich_memories.tracks.cameras import HouseholdCameras
from immich_memories.tracks.clocks import PictureFix
from immich_memories.tracks.events import EventEvidence, EventShot, event_shot
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.matching import match_tracks
from immich_memories.tracks.outings import Special
from immich_memories.tracks.routes import Role
from tests.tracks.outings import OFFICIAL, days, film, keep, loop, out, photos, taken_by
from tests.tracks.synthetic import Fix

NUMBERS = "A person wearing a race bib runs down a street."
PARK = "People walk in a park."
FILMED = date(2024, 6, 1)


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
    ("sport", "km", "kmh"),
    [("running", 5, 10), ("Handcycle", 60, 20), ("wheelchair_push_run", 10, 7), ("swimming", 2, 3),
     ("NordicSki", 40, 14), ("dragon_boat", 3, 9), ("", 15, 6)],
)  # fmt: skip
def test_the_pictures_show_an_event_however_somebody_takes_part(tracks, sport, km, kmh):
    way = out(km, kmh=kmh)
    taken = photos(way, 12)

    event, _ = event_in(tracks, way, taken, described(taken, NUMBERS), sport=sport)

    assert event.evidence is EventEvidence.CAPTIONS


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


@pytest.mark.parametrize(("person", "is_event"), [(False, False), (True, True)])
def test_pictures_of_an_event_from_one_spot_are_a_spectators(tracks, person, is_event):
    """A ride there, an hour beside the course, and home. With the film's person in one of them it
    is theirs."""
    there = out(9, kmh=15)
    stood = [
        Fix(there[-1].time + timedelta(minutes=m), there[-1].lat, there[-1].lon)
        for m in range(1, 60)
    ]
    home = [
        Fix(stood[-1].time + timedelta(minutes=2 * n), f.lat, f.lon)
        for n, f in enumerate(there[-20::-20], 1)
    ]
    seen = photos(stood, 40, person=person)

    ride = [*there, *stood, *home]
    assert (
        event_in(tracks, ride, seen, described(seen, NUMBERS), sport="cycling")[0] is not None
    ) is is_event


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

    assert event.evidence is EventEvidence.PHOTOGRAPHERS


def test_pictures_that_name_no_camera_are_no_photographers(tracks):
    """A family's own pictures lose their camera's name in many an export."""
    run = out(21.1, kmh=10)
    nameless = photos(run, 12, camera=None, person=True)

    assert event_in(tracks, run, [*nameless, *photos(run, 1, name="mine")])[0] is None


@pytest.mark.parametrize("official", [9, 0])
def test_fewer_than_ten_are_not(tracks, official):
    run = out(21.1, kmh=10)
    taken = photos(run, official, camera=OFFICIAL, person=True) + photos(run, 25, name="mine")

    assert event_in(tracks, run, taken)[0] is None


@pytest.mark.parametrize(("tied", "is_event"), [(6, True), (5, False)])
def test_some_of_the_ten_have_to_be_tied_to_the_outing_by_time_or_place(tracks, tied, is_event):
    """Organisers hand out pictures with no place and the time of the export."""
    run = out(21.1, kmh=10)
    solid = photos(run, tied, camera=OFFICIAL, person=True)
    loose = [
        PictureFix(f"loose-{n}", run[40].time.timestamp() + n, 0, None, OFFICIAL, True)
        for n in range(11)
    ]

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


def _around(*used):
    """The cameras of a film with this library around it."""
    asked = []

    def more():
        asked.append(True)
        return [picture for cameras in used for picture in taken_by(cameras)]

    return HouseholdCameras((), more), asked


@pytest.mark.parametrize(
    ("library", "own"),
    [
        # Ten years of pictures, a second camera now and then, and one of somebody at one party.
        ({"phone": 1000, "large": 40, "guest": 1}, {"phone", "large"}),
        # Three weeks of pictures, the last three days by a new phone.
        ({"phone": 21, "new phone": 3}, {"phone", "new phone"}),
        ({"phone": 4}, {"phone"}),
    ],
    ids=["ten years", "a new phone", "four days"],
)
def test_a_camera_is_judged_by_its_share_of_this_librarys_days(library, own):
    cameras, asked = _around(library)

    names = {*library, "photographer"}

    assert {name for name in names if cameras.is_own(name, FILMED)} == own
    assert {name for name in names if cameras.is_foreign(name, FILMED)} == names - own
    # However many cameras: the library is asked once.
    assert asked == [True]


def test_the_day_itself_says_nothing_about_whose_camera_it_is():
    """In a library of three days, a photographer's morning is a third of them."""
    cameras, _ = _around({"phone": 3, "photographer": 1})

    assert cameras.is_foreign("photographer", date(2020, 1, 1))
    assert not cameras.is_foreign("phone", date(2020, 1, 1))


def test_a_picture_that_names_no_camera_is_nobodys_evidence():
    cameras, _ = _around({"phone": 90})

    assert not cameras.is_foreign(None, FILMED) and not cameras.is_own(None, FILMED)


def test_where_there_is_no_other_day_nobody_is_a_photographer():
    cameras, _ = _around({})

    assert not cameras.is_foreign("any", FILMED)


def test_when_the_library_cant_say_nobody_is_a_photographer(caplog):
    def broken():
        raise OSError("http://private-host")

    cameras = HouseholdCameras((), broken)

    assert not cameras.is_foreign("any", FILMED) and not cameras.is_foreign("other", FILMED)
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
    # The long walk of another day adds something to it.
    assert [day.day.day for day in routes.days] == [1, 2]
    assert Special.EVENT in routes.days[1].special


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
        ("A swimmer with a start number on their arm", EventShot.START_NUMBER),
        ("People gathered at the starting line", EventShot.START),
        ("A dragon boat race on a lake", EventShot.COURSE),
        ("A baby wearing a bib eats", None),
        ("A child finishing a puzzle of a race car", None),
        ("People walk in a park", None),
    ],
)
def test_what_a_caption_says_of_an_event(caption, shows):
    assert event_shot(caption) is shows
