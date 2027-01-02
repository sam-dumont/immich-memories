"""An outing names its venue only with evidence from that outing."""

from datetime import datetime

import numpy as np
import pytest

from immich_memories.analysis.events.recording import Recording
from immich_memories.config.loader import Config
from immich_memories.route_map.named_ways import Passed
from immich_memories.timeperiod import DateRange
from immich_memories.titles.film_title import resolve_film_title
from immich_memories.tracks.line import Line

START = datetime(2033, 5, 6, 8)


def ring(turns):
    angle = np.linspace(0, turns * 2 * np.pi, 800 * turns)
    line = Line(
        START.timestamp() + angle * 100,
        1000 * np.sin(angle) / 111200,
        1000 * np.cos(angle) / 111200,
        np.full(angle.shape, 50.0),
    )
    return Recording("cycling", START, turns * 6283, frozenset(), line, (("Hillford", (0.0, 0.0)),))


@pytest.fixture
def circuit(monkeypatch):
    from immich_memories.route_map import named_ways

    # WHY: use a fictional venue in place of the shipped geography.
    monkeypatch.setattr(
        named_ways,
        "passed_on",
        lambda *_: [Passed(frozenset({"circuit"}), "Circuit de Valbois", 3141, 6283)],
    )


def card(rec, *, event=None, private=False):
    cfg = Config()
    cfg.title_screens.locale = "fr"
    return resolve_film_title(
        enabled=False,
        title_override=None,
        clips=[],
        config=cfg,
        memory_type="special_day",
        date_range=DateRange(START, START),
        person_names=[],
        memory_preset_params={
            "day": START.date(),
            "occasion": {"kind": "outing"},
            "outing_activity": "ride",
        },
        recording=rec,
        event=event,
        privacy_mode=private,
    )[0]


def test_course_and_laps_name_the_activity_offline(circuit):
    assert card(ring(3)) == "Vélo sur le circuit de Valbois · 2033"
    assert card(ring(3), event=lambda: "Trophy") == "Trophy"
    assert "Valbois" not in card(ring(1))
    assert "Valbois" not in card(ring(3), private=True)


@pytest.mark.parametrize(
    ("sign", "expected"),
    [
        (
            "Driving course for Robin 2245|Circuit of Oakford (voucher 135)",
            "Driving course · Circuit of Oakford, 2024",
        ),
        ("Run|Oakford Stadium", "Run · Oakford Stadium, 2024"),
        ("Skiing|Ski area Oakford", "Skiing · Ski area Oakford, 2024"),
        ("Run|Oakford", ""),
        ("Run|Oakford Stadium 1234", ""),
        ("Run|Pit Lane", ""),
        ("Run|Oakford Stadium|Circuit of Oakford", ""),
    ],
)
def test_independent_venue_pictures_never_copy_booking_details(tmp_path, sign, expected):
    from immich_memories.db import open_store
    from tests.store.test_event_names import immich_with, race, title

    cfg = Config()
    cfg.title_screens.locale = "en"
    cfg.database.url = f"sqlite:///{tmp_path / 'test.db'}"
    store = open_store(cfg)
    client = immich_with({key: sign.replace("|", "\n") for key in ("race-00", "race-04")})
    for _ in range(2):
        assert (title(store, cfg, client, race()) or "") == expected


def test_public_query_uses_the_mapped_venue_only_away_from_home(circuit):
    from immich_memories.analysis.events.film import _Home, _outing
    from tests.store.test_event_names import race

    rec = ring(3)
    public = _outing(race(), _Home(45, 34, "Faraway"), rec)
    assert public and public.endpoints == ("Circuit de Valbois",)
    assert _outing(race(), _Home(0, 0, "Hillford"), rec) is None


def test_an_unrelated_stop_at_a_venue_does_not_name_the_day(tmp_path):
    from immich_memories.db import open_store
    from tests.store.test_event_names import immich_with, picture, title

    cfg = Config()
    cfg.database.url = f"sqlite:///{tmp_path / 'day.db'}"
    store = open_store(cfg)
    client = immich_with({"stop": "Run\nStadium of Oakford"})
    shown = [
        picture("stop", 0),
        *[picture(f"away-{i}", 210 + i, at=(45.0, 12.0), town="Far Bay") for i in range(5)],
    ]
    assert title(store, cfg, client, shown) is None


@pytest.mark.parametrize("line", ["StadiumOakford", "Oakford Stadium of"])
def test_a_partial_place_name_never_matches_the_venue(line):
    from immich_memories.analysis.events.venues import signed_venue
    from tests.test_cross_reference import group

    assert signed_venue(group(line, "Run")) == {}


@pytest.mark.parametrize(
    ("sport", "expected"),
    [
        ("walking", "walking"),
        ("alpine_skiing", "skiing"),
        ("e_biking", "cycling"),
        ("horseback_riding", ""),
        ("inline_skating", ""),
    ],
)
def test_device_activity_keeps_the_specific_sport(sport, expected):
    from immich_memories.analysis.events.recording import device_sport

    assert device_sport(sport) == expected


def test_a_passing_sign_does_not_locate_a_whole_ride():
    from immich_memories.analysis.events.venues import signed_venue
    from tests.test_cross_reference import group

    assert not signed_venue(group("CIRCUIT OF OAKFORD", sport="cycling", metres=30000))
    assert not signed_venue(group("RUN|OAKFORD STADIUM"))
    assert not signed_venue(
        group("OAKFORD STADIUM", "OAKFORD STADIUM", sport="running", metres=18000)
    )
    assert (
        signed_venue(group("RUN|OAKFORD STADIUM", "OAKFORD STADIUM"))["site"] == "Oakford Stadium"
    )
