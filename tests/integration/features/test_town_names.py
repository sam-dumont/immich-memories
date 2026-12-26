"""A film away from home names the town in its title and captions, from discovery to the file.

`generate` runs the real Basic editor (`real_editor.py`) with `network.geocoding` on, asking a
Nominatim of the test's own over HTTP. The town, village and suburb are invented.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from tests.e2e.fake_immich import FakeImmichServer
from tests.integration.features.nominatim_server import nominatim
from tests.integration.features.real_editor import ASKING_FOR_PLACES, generate, home_on, run

pytestmark = [pytest.mark.integration, pytest.mark.fake_immich_only("reads the plan's places")]

_ADDRESS = {
    "suburb": "Lower Quay",
    "village": "Little Haven",
    "town": "Northcape Town",
    "state": "Finnmark",
    "country": "Norway",
    "country_code": "no",
}


def _white(film: Path, at: float, crop: str) -> float:
    """The share of a cropped frame as bright as lettering (drawn at 85 % opacity)."""
    frame = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-ss", f"{at}", "-i", str(film), "-frames:v", "1"]
        + ["-vf", f"crop={crop},format=gray", "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
    ).stdout
    assert frame, f"no frame at {at}s"
    return sum(value > 200 for value in frame) / len(frame)


@pytest.mark.feature("trip.town-names")
def test_a_trip_film_is_titled_and_captioned_after_its_town(
    tmp_path: Path, fake_immich: FakeImmichServer
):
    with nominatim(_ADDRESS) as (url, asked):
        # No outbound trap: geopy sends even a loopback request to a configured proxy. The
        # Nominatim above is the only host this config allows besides the fake Immich.
        home = home_on(tmp_path / "home", fake_immich, {})
        config = yaml.safe_load(home.config_path.read_text())
        config["network"] = {"geocoding": True, "geocoding_url": url}
        # From here on "away" holds only the two days at the cape.
        config["trips"]["min_distance_km"] = 2350
        # One named style: `auto` draws one of five at random, and the lettering is measured below.
        config["title_screens"] = {"locale": "en", "style_mode": "modern_warm"}
        home.write_config(config)

        film = generate(
            home,
            "--memory-type",
            "trip",
            "--year",
            "2025",
            "--trip-index",
            "1",
            "--include-photos",
            "--no-music",
            "--quiet",
            runner=lambda *args: run(*args, child=ASKING_FOR_PLACES),
        )

    assert asked, "the film never asked the geocoder it was given"
    attempt = Path(film.plan["__attempt_dir__"])
    titles = json.loads((attempt / "cut-titles.private.json").read_text())
    assert titles["title"] == "A WEEKEND IN NORTHCAPE TOWN, NORWAY, JULY 2025"
    places = json.loads((attempt / "derived-decisions" / "story-places.private.json").read_text())
    assert [held["place"] for held in places["held"]] == ["Northcape Town"]
    assert film.film.name.startswith("trip_northcape_town_norway_2025-07-16_")
    # Neither smaller name reached anything the run wrote about the film.
    written = " ".join(p.read_text() for p in attempt.rglob("*.json"))
    assert "Little Haven" not in written
    assert "Lower Quay" not in written
    # And the lettering is in the file: the title card, then the place in the top left corner.
    # Measured across the middle, the one band both renderers letter: with a GPU the title is
    # large on three lines, without one (CI) it is small on a single line.
    assert _white(film.film, 1.5, "iw*4/5:ih/12:iw/10:ih*13/30") > 0.05
    assert _white(film.film, 5.0, "iw/4:ih/12:iw/40:ih/24") > 0.05
