"""Event searches use only the two ends of an outing."""

from datetime import UTC, datetime

from immich_memories.analysis.events.film import _Home, _outing
from immich_memories.api.models import ExifInfo
from tests.conftest import make_asset


def _route(*towns: str):
    photos = []
    for hour, town in enumerate(towns):
        asset = make_asset(str(hour), file_created_at=datetime(2031, 3, 5, hour, tzinfo=UTC))
        asset.exif_info = ExifInfo(city=town, latitude=20, longitude=30, country="Canada")
        photos.append(asset)
    return photos


def test_a_busy_lunch_stop_is_neither_end_of_the_ride():
    photos = _route("Oakford", "Millbank", "Millbank", "Lakebury")
    outing = _outing(photos, _Home(0, 0, "Homeford"))
    assert outing and outing.towns == ("Oakford", "Lakebury")


def test_a_private_endpoint_is_never_replaced_by_a_stop():
    photos = _route("Homeford", "Millbank", "Lakebury")
    outing = _outing(photos, _Home(0, 0, "Homeford"))
    assert outing and outing.towns == ("Lakebury",)
    assert _outing(_route("Homeford", "Millbank", "Homeford"), _Home(0, 0, "Homeford")) is None


def test_only_the_recording_of_these_pictures_can_break_a_tie(tmp_path):
    import json

    from immich_memories.analysis.events.recording import recording_for
    from immich_memories.tracks.routes import ROUTES_FILE

    photos = _route("Oakford", "Lakebury")
    photos[0].local_date_time = datetime(2031, 3, 5, 2, tzinfo=UTC)
    day = {
        "sport": "ride",
        "metres": 24800,
        "length_by": "device",
        "pictures": [{"asset_id": "0"}, {"asset_id": "1"}],
        "pieces": [
            {
                "start": photos[0].file_created_at.timestamp(),
                "end": photos[1].file_created_at.timestamp(),
            }
        ],
    }
    file = tmp_path / ROUTES_FILE
    assert recording_for(tmp_path, photos) is None
    file.write_text(json.dumps({"days": [day]}))
    found = recording_for(tmp_path, photos)
    assert found and found.metres == 24800 and not found.sport
    assert found.local_start == datetime(2031, 3, 5, 2)
    assert recording_for(tmp_path, [make_asset("other")]) is None
    file.write_text(json.dumps({"days": [day, day]}))
    assert recording_for(tmp_path, photos) is None
    day["length_by"] = "doubtful"
    file.write_text(json.dumps({"days": [day]}))
    assert recording_for(tmp_path, photos) is None
    file.write_text("bad")
    assert recording_for(tmp_path, photos) is None


def test_a_town_and_a_sport_are_no_reason_to_search(tmp_path):
    from immich_memories.analysis.events.recognise import Group, Lookup, recognise
    from immich_memories.analysis.events.signs import SignPicture
    from immich_memories.config import Config
    from immich_memories.db import open_store

    config = Config()
    config.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    store = open_store(config)
    photos = _route("Oakford", "Lakebury")
    outing = _outing(photos, _Home(0, 0, "Homeford"))
    assert outing
    asked = []
    signs = (SignPicture("0", outing.start, ("Ordinary sign",), captioned=True),)
    group = Group(("0",), (outing.start, outing.start), signs, outing.towns, outing=outing)
    recognise(store, group, None, Lookup("test", asked.append))
    assert not asked


def test_a_dated_finish_banner_confirms_an_independently_proven_edition(tmp_path):
    from dataclasses import replace

    from immich_memories.analysis.events.recognise import Group, recognise
    from immich_memories.analysis.events.records import Event, keep_event
    from immich_memories.analysis.events.signs import SignPicture
    from immich_memories.config import Config
    from immich_memories.db import open_store
    from immich_memories.tracks.events import EventShot

    config = Config()
    config.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    store = open_store(config)
    past = datetime(2030, 3, 5)
    today = past.replace(year=2031)
    place = (20.0, 30.0)
    name = "Oakford Lakebury Classic"
    keep_event(
        store,
        Event(
            past,
            past,
            name=name,
            status="proven",
            source="search",
            page="https://event.example/edition",
            place=place,
        ),
    )
    start = SignPicture("start", today, (), shows=EventShot.START)
    finish = SignPicture("end", today, (name, "2031"), shows=EventShot.FINISH)
    for i, (banner, expected) in enumerate(
        [
            (finish, name),
            (replace(finish, lines=(name, "2030")), None),
            (replace(finish, lines=("Oakford Lakebury", "2031")), None),
            (replace(finish, proves=False), None),
            (replace(finish, shows=EventShot.COURSE), None),
        ]
    ):
        group = Group(
            (str(i),), (today, today), (start, banner), ("Oakford", "Lakebury"), place=place
        )
        assert recognise(store, group, None, None).shown == expected


def test_a_last_picture_midway_cannot_name_the_finish(tmp_path):
    import json
    from types import SimpleNamespace

    from immich_memories.analysis.events.recording import recording_for
    from immich_memories.config import Config
    from immich_memories.timeperiod import DateRange
    from immich_memories.titles.film_title import resolve_film_title
    from immich_memories.tracks.kept_lines import packed
    from immich_memories.tracks.line import Line
    from immich_memories.tracks.reading import Recording
    from immich_memories.tracks.routes import ROUTES_FILE

    photos = _route("Oakford", "Millbank", "Lakebury")
    points = []
    for i, photo in enumerate(photos):
        photo.exif_info.latitude += i / 10
        points.append((photo.file_created_at.timestamp(), photo.exif_info.latitude, 30, None))
    line = Line.of(points)
    day = {
        "sport": "ride",
        "length_by": "device",
        "metres": 22000,
        "pictures": [{"asset_id": p.id} for p in photos],
        "pieces": [
            {"track_id": "day", "clock_difference": 0, "start": line.start, "end": line.end}
        ],
    }
    (tmp_path / ROUTES_FILE).write_text(json.dumps({"days": [day]}))

    class Index:
        sport = "cycling"

        def lines(self, track_id):
            assert track_id == "day"
            return packed([Recording(line, self.sport)])

    skates = Index()
    skates.sport = "inline_skating"
    assert recording_for(tmp_path, photos, skates).sport == ""
    track = recording_for(tmp_path, photos, Index())
    assert track.sport == "cycling"
    for selected, expected in [(photos[:2], "Oakford"), (photos, "Lakebury"), (photos[1:2], None)]:
        assets = [SimpleNamespace(asset=p) for p in selected]
        day = photos[0].file_created_at
        result = resolve_film_title(
            enabled=False,
            title_override=None,
            config=Config(title_screens={"locale": "en"}),
            memory_type="special_day",
            date_range=DateRange(day, day),
            clips=assets,
            person_names=[],
            memory_preset_params={
                "day": day.date(),
                "occasion": {"kind": "outing"},
                "outing_activity": "ride",
            },
            recording=track,
        )
        if expected:
            assert result[0] == f"Bike ride · {expected}"
        else:
            assert "Millbank" not in result[0]
