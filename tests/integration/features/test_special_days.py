"""The special-days catalogue from the terminal: discover-days, days-due, days-export, days-import.

The fixture library is one month, most of it a road trip, and a trip's days are the trip
film's, never special days. So each home here measures "away" from 2,350 km, where only the
two days at Nordkapp are far enough, and asks a trip to last sixty days, so those two days are
days away rather than a trip of their own. On Basic, nothing reads a picture: a day counts only
when the app can name its occasion itself, from the people registry. Here that is Kit's birthday
party: Kit is the owner's child, born on 5 July. A day away is an event, which takes a reader to
name, so Basic leaves the cape days out, and holidays are the holiday film's (#2667).
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import pytest

from tests.features.cli_harness import UserHome, basic_config
from tests.integration.features.conftest import _knows_the_household
from tests.integration.features.immich_server import LibraryServer

# Both days at Nordkapp, the furthest the trip went: away from home, so events.
_CAPE = ("2025-07-16", "2025-07-17")
# The day the scan finds: a close family birthday, named by the app by first name.
_BIRTHDAY = "2025-07-05"


@pytest.fixture(scope="module")
def titles() -> dict[str, str]:
    return {_BIRTHDAY: "Kit's birthday"}


@pytest.fixture
def home(fresh_home: UserHome, immich: LibraryServer) -> UserHome:
    config = basic_config(immich.base_url, immich.api_key, fresh_home)
    config["trips"] |= {"min_distance_km": 2350, "min_duration_days": 60}
    fresh_home.write_config(config)
    _knows_the_household(fresh_home, immich)
    return fresh_home


def _ok(home: UserHome, *args: str) -> str:
    result = home.run(*args)
    assert result.returncode == 0, result.explain()
    return result.output


def _days(catalogue: list[dict]) -> dict[str, str]:
    """Each catalogued day's title (the catalogue's own markers left out)."""
    return {entry["day"]: entry["title"] for entry in catalogue if "day" in entry}


def _export(home: UserHome) -> list[dict]:
    result = home.run("days-export")
    assert result.returncode == 0, result.explain()
    return json.loads(result.stdout)


def _due(home: UserHome, on: str) -> list[str]:
    """The catalogued days `days-due --on` lists, as 'day title'."""
    shown = _ok(home, "days-due", "--on", on)
    return [
        f"{m.group(1)} {m.group(2)}"
        for m in re.finditer(r"ago\s+(\d{4}-\d\d-\d\d)\s+(.+?)\s{2,}", shown)
    ]


@pytest.mark.feature("special-days.discover")
def test_discover_days_catalogues_named_occasions_resumes_and_replaces_one_year(
    home: UserHome, tmp_path: Path, titles: dict[str, str]
):
    found = _ok(
        home,
        "discover-days",
        "--since",
        "2025",
        "--until",
        "2025",
    )
    catalogue = _export(home)
    resumed = _ok(home, "discover-days", "--since", "2025", "--until", "2025")
    after_resume = _export(home)
    # The owner's own edit: a day by hand in 2025, one in 2024, and one scanned day retitled.
    edited = [
        {"day": "2024-12-24", "title": "The night before", "subtitle": "", "what": "by hand"},
        {"day": "2025-07-02", "title": "Kit learns to ride", "subtitle": "", "what": "by hand"},
        *(
            entry | {"title": "Kit turns five"} if entry.get("day") == _BIRTHDAY else entry
            for entry in catalogue
        ),
    ]
    edited_file = tmp_path / "days.json"
    edited_file.write_text(json.dumps(edited))
    _ok(home, "days-import", "--from", str(edited_file))
    # Rescanned with the birthday's date kept out, as a household holiday would be.
    replaced = _ok(
        home,
        "discover-days",
        "--replace",
        "--since",
        "2025",
        "--until",
        "2025",
        "--also-skip",
        "07-05",
    )
    after_replace = _days(_export(home))

    assert _days(catalogue) == titles, found
    assert f"{_BIRTHDAY}  {titles[_BIRTHDAY]}" in found
    assert "1 special days in the catalogue" in found
    # The cape days were away from home: events, which Basic has no reader to name.
    assert not any(day in found for day in _CAPE)
    # A second scan resumes: the year is not read again and the catalogue stays as it was.
    assert "2025: already scanned" in resumed
    assert after_resume == catalogue
    # --replace rescans 2025 alone: its birthday is judged again (and gone, with 07-05 kept
    # out), and 2024 is never touched. Basic has no model to judge the day added by hand, so
    # that row is kept as it was, and the run says so.
    assert re.search(
        r"--replace: re-scanning 2025-2025 and replacing the \d+ special day", replaced
    )
    assert "1 special day(s) outside the period are kept" in replaced, replaced
    assert "no text model: 1 event day(s) of 2025-2025 are kept" in replaced, replaced
    assert after_replace == {
        "2024-12-24": "The night before",
        "2025-07-02": "Kit learns to ride",
    }


@pytest.mark.feature("special-days.due")
def test_days_due_lists_the_anniversaries_within_three_days(home: UserHome, titles: dict[str, str]):
    _ok(
        home,
        "discover-days",
        "--since",
        "2025",
        "--until",
        "2025",
    )

    three_before = _due(home, "2026-07-02")
    on_the_day = _due(home, "2026-07-05")
    three_after = _due(home, "2026-07-08")
    four_after = _due(home, "2026-07-09")
    today = _ok(home, "days-due")

    birthday = [f"{_BIRTHDAY} {titles[_BIRTHDAY]}"]
    assert three_before == on_the_day == three_after == birthday
    assert four_after == []
    assert f"checked against {date.today():%Y-%m-%d}" in today or (
        f"checked against {date.fromordinal(date.today().toordinal() - 1):%Y-%m-%d}" in today
    ), today


@pytest.mark.feature("special-days.export-import")
def test_an_edited_export_replaces_the_catalogue(
    home: UserHome, tmp_path: Path, titles: dict[str, str]
):
    _ok(
        home,
        "discover-days",
        "--since",
        "2025",
        "--until",
        "2025",
    )
    exported = tmp_path / "days.json"
    _ok(home, "days-export", "--to", str(exported))
    catalogue = json.loads(exported.read_text())
    # A missed day added and a title the owner wants worded their way.
    edited = [
        {"day": "2025-07-02", "title": "Kit learns to ride", "subtitle": "", "what": "by hand"},
        *(entry | {"title": "Kit turns five"} if "day" in entry else entry for entry in catalogue),
    ]
    exported.write_text(json.dumps(edited))

    imported = _ok(home, "days-import", "--from", str(exported))
    after = _export(home)

    assert _days(catalogue) == titles
    assert "catalogue records imported" in imported
    assert _days(after) == {"2025-07-02": "Kit learns to ride", _BIRTHDAY: "Kit turns five"}
    assert _due(home, "2026-06-29") == ["2025-07-02 Kit learns to ride"]
    assert _due(home, "2026-07-08") == [f"{_BIRTHDAY} Kit turns five"]


@pytest.mark.feature("special-days.discover")
@pytest.mark.fake_immich_only("a synthetic loop and its pictures")
def test_discover_days_revisits_a_year_with_a_recorded_outing(tmp_path, fake_immich, outbound_trap):
    from dataclasses import replace

    from tests.integration.features.real_editor import library_with_held
    from tests.integration.features.recordings import lay, race_pictures
    from tests.tracks.outings import loop
    from tests.tracks.synthetic import LAT, LON, START, gpx

    trail = loop(24, kmh=5)
    pictures = tuple(
        replace(
            picture,
            taken_at=fix.time.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            place=replace(picture.place, latitude=fix.lat, longitude=fix.lon),
            zone="UTC",
        )
        for picture, fix in zip(race_pictures(), trail[12::23], strict=False)
    )
    with library_with_held(tmp_path, fake_immich, pictures) as server:
        home = UserHome(tmp_path / "home", extra_env=tuple(outbound_trap.env().items()))
        config = basic_config(server.base_url, server.api_key, home)
        config["trips"] |= {"homebase_latitude": LAT, "homebase_longitude": LON}
        home.write_config(config)
        scan = ("discover-days", "--since", "2024", "--until", "2024")
        _ok(home, *scan)
        assert _days(_export(home)) == {}
        lay(home, {"loop.gpx": gpx(trail, sport="hiking")})
        _ok(home, *scan)
        [outing] = [row for row in _export(home) if "day" in row]
        assert outing["day"] == START.date().isoformat()
        assert outing["window"] == [START.isoformat(), trail[-1].time.isoformat()]
        assert "already scanned" in _ok(home, *scan)
        edited = tmp_path / "edited.json"
        event = {"day": outing["day"], "title": "End of term", "subtitle": "", "what": "by hand"}
        edited.write_text(json.dumps([event]))
        _ok(home, "days-import", "--from", str(edited))
        _ok(home, *scan, "--replace")
        assert _days(_export(home)) == {event["day"]: event["title"]}
