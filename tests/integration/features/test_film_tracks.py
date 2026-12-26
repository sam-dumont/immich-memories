"""A film run through the real CLI looks for its recordings and reports counts, never places."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest

from tests.features.cli_harness import UserHome
from tests.integration.features.library import DEPARTURE_DAY, day_args, shipped_on
from tests.integration.features.recordings import journey_files, put
from tests.tracks.synthetic import fit, ride


@pytest.fixture
def journey_home(library_home: UserHome) -> Iterator[UserHome]:
    """The shared home with a recording that passes every place the trip was photographed at."""
    yield from put(library_home, journey_files())


@pytest.fixture
def recorded_home(library_home: UserHome) -> Iterator[UserHome]:
    """The shared home with one ride past a filmed picture, and one file that is no track."""
    pictured = next(p for p in shipped_on(DEPARTURE_DAY) if p.place is not None)
    taken = datetime.fromisoformat(pictured.taken_at.replace("Z", "+00:00"))
    fixes = ride(
        start=taken - timedelta(minutes=30),
        hours=2,
        lat=pictured.place.latitude,
        lon=pictured.place.longitude,
    )
    yield from put(library_home, {"private-loop.fit": fit(fixes), "private-notes.gpx": b"hello"})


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
    saved = list(journey_home.root.rglob("tracks.private.json"))
    assert len(saved) == 1 and "latitude" not in saved[0].read_text()
    assert "private-" not in report.stdout
