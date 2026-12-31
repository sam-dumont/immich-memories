"""A film run through the real CLI looks for its recordings and reports counts, never places."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import pytest

from tests.e2e.fake_library import ALL_PICTURES, TRIP_DAYS
from tests.features.cli_harness import UserHome
from tests.integration.features.library import DEPARTURE_DAY, day_args, shipped_on
from tests.tracks.synthetic import Fix, fit, gpx, ride


def _put(home: UserHome, files: dict[str, bytes]) -> Iterator[UserHome]:
    folder = home.root / ".immich-memories" / "tracks"
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (folder / name).write_bytes(content)
    yield home
    for name in files:
        (folder / name).unlink()


@pytest.fixture
def journey_home(library_home: UserHome) -> Iterator[UserHome]:
    """The shared home with a recording that passes every place the trip was photographed at."""
    stops: dict[datetime, Fix] = {}
    for p in ALL_PICTURES:
        if p.place is not None and TRIP_DAYS[0] <= p.day <= TRIP_DAYS[1]:
            at = datetime.fromisoformat(p.taken_at.replace("Z", "+00:00"))
            stops[at] = Fix(at, p.place.latitude, p.place.longitude)
    by_day: dict[date, list[Fix]] = {}
    for at in sorted(stops):
        by_day.setdefault(at.date(), []).append(stops[at])
    days = [fixes for fixes in by_day.values() if len(fixes) > 1]
    # Each day starts where the one before ended, as a journey does.
    files = {}
    for number, fixes in enumerate(days):
        if number:
            slept = days[number - 1][-1]
            fixes = [replace(slept, time=fixes[0].time - timedelta(hours=1)), *fixes]
        files[f"private-day-{number}.gpx"] = gpx(_joined_up(fixes), sport="cycling")
    yield from _put(library_home, files)


def _joined_up(stops: list[Fix]) -> list[Fix]:
    """A position every minute from stop to stop."""
    fixes = [stops[0]]
    for last, stop in pairwise(stops):
        steps = max(1, round((stop.time - last.time).total_seconds() / 60))
        for step in range(1, steps + 1):
            share = step / steps
            fixes.append(
                Fix(
                    last.time + share * (stop.time - last.time),
                    last.lat + share * (stop.lat - last.lat),
                    last.lon + share * (stop.lon - last.lon),
                )
            )
    return fixes


def _ride_past_a_picture() -> list[Fix]:
    pictured = next(p for p in shipped_on(DEPARTURE_DAY) if p.place is not None)
    taken = datetime.fromisoformat(pictured.taken_at.replace("Z", "+00:00"))
    return ride(
        start=taken - timedelta(minutes=30),
        hours=2,
        lat=pictured.place.latitude,
        lon=pictured.place.longitude,
    )


@pytest.fixture
def recorded_home(library_home: UserHome) -> Iterator[UserHome]:
    """The shared home with one ride past a filmed picture, and one file that is no track."""
    files = {"private-loop.fit": fit(_ride_past_a_picture()), "private-notes.gpx": b"hello"}
    yield from _put(library_home, files)


@pytest.mark.feature("tracks.match")
def test_a_run_reports_its_recordings_in_counts_and_an_unreadable_one_stops_nothing(
    recorded_home: UserHome,
):
    cut = recorded_home.run(*day_args(DEPARTURE_DAY), "--no-render", scripted_selection=True)
    assert cut.returncode == 0, cut.explain()
    run_id = re.findall(r"runs render (\d{8}_\d{6}_[0-9a-f]{4})", cut.output)[0]

    report = recorded_home.run("report", run_id, "--json")

    counts = json.loads(report.stdout)["tracks"]
    assert (counts["found"], counts["unreadable"]) == (1, 1)
    # A handful of pictures is no reason for a map: the recording is seen and left out.
    assert (counts["used"], counts["role"]) == (0, "none")
    assert "private-" not in report.stdout


@pytest.mark.feature("tracks.match")
def test_the_recordings_of_a_journey_lead_its_film(journey_home: UserHome):
    cut = journey_home.run(
        *("generate", "--memory-type", "trip", "--year", "2025", "--trip-index", "1"),
        *("--include-photos", "--no-music", "--quiet", "--no-render"),
        scripted_selection=True,
    )
    assert cut.returncode == 0, cut.explain()
    run_id = re.findall(r"runs render (\d{8}_\d{6}_[0-9a-f]{4})", cut.output)[0]

    report = journey_home.run("report", run_id, "--json")

    counts = json.loads(report.stdout)["tracks"]
    assert (counts["role"], counts["used"] >= 3) == ("centre", True)
    [saved] = journey_home.root.rglob("tracks.private.json")
    days = json.loads(saved.read_text())["days"]
    # Of positions it keeps those of the towns on the way, and no other.
    assert all(
        set(town) == {"latitude", "longitude", "asset_ids"}
        for d in days
        for town in d.pop("places")
    )
    assert not re.search(r"latitude|longitude|\blat\b|\blon\b", json.dumps(days))
    assert "private-" not in report.stdout


@pytest.mark.feature("tracks.folders")
def test_a_film_uses_a_recording_from_a_mounted_folder(library_home: UserHome, tmp_path: Path):
    """Named in the environment only, read by the film's own look, and left out once it is gone."""
    mount = tmp_path / "mount"
    (mount / "2025").mkdir(parents=True)
    (mount / "2025" / "private-loop.fit").write_bytes(fit(_ride_past_a_picture()))
    env = {"IMMICH_MEMORIES_TRACKS__FOLDERS": json.dumps([str(mount)])}

    def counts() -> dict[str, int]:
        cut = library_home.run(
            *day_args(DEPARTURE_DAY), "--no-render", scripted_selection=True, env=env
        )
        assert cut.returncode == 0, cut.explain()
        run_id = re.findall(r"runs render (\d{8}_\d{6}_[0-9a-f]{4})", cut.output)[0]
        report = library_home.run("report", run_id, "--json", env=env)
        assert "private-" not in report.stdout and str(mount) not in report.stdout
        return json.loads(report.stdout)["tracks"]

    there = counts()
    assert (there["files"], there["found"], there["away"]) == (1, 1, 0)

    mount.rename(tmp_path / "unplugged")
    gone = counts()
    assert (gone["files"], gone["found"], gone["away"]) == (0, 0, 1)
