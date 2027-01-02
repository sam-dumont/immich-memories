"""What a film may show of a ride's power, on the day and on replay."""

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.line import Zones
from immich_memories.tracks.matching import match_tracks
from immich_memories.tracks.power import mean_power, power_for_map
from immich_memories.tracks.rules import SportFamily
from immich_memories.tracks.saved_routes import load_film_routes
from tests.route_map.test_totals import going_of, rows, totals_of, travelled
from tests.tracks.outings import film, keep, photos
from tests.tracks.synthetic import ride


def test_a_fast_ride_with_too_little_power_keeps_its_route_and_heart_rate(tmp_path):
    library = TrackLibrary(tmp_path / "tracks")
    library.ensure_folder()
    # Coasting counts. Readings in blocks of five, three zero and two at 50 W.
    fixes = [
        replace(point, watts=50 if i % 5 < 2 else 0, bpm=130 + i % 23, alt=100)
        for i, point in enumerate(ride(kmh=22, hours=1, every=5))
    ]
    keep(library, "ride", fixes, "cycling")
    routes, _ = match_tracks(library, film(photos(fixes, 18)))
    routes.save(tmp_path / "cut")

    for result in (routes, load_film_routes(tmp_path / "cut", library)):
        [day] = result.days
        [piece] = day.pieces
        assert np.isnan(piece.line.powers).all()
        np.testing.assert_array_equal(piece.line.hearts, [point.bpm for point in fixes])
        assert day.metres == pytest.approx(22_000, rel=0.01)
        words = " ".join((*totals_of(day, "en"), *going_of(day, 0.5)))
        assert "22 km/h" in words and "bpm" in words and " W" not in words
    [file] = library.refresh().tracks
    [original] = library.recordings(file)
    assert mean_power(original.line) == pytest.approx(20)


@pytest.mark.parametrize(
    ("sport", "kmh", "watts", "drop"),
    [
        ("cycling", 12, 20, 0),
        ("cycling", 22, 40, 0),
        ("cycling", 30, 20, 800),
        ("e_biking", 22, 20, 0),
        ("running", 18, 12, 0),
    ],
)
def test_a_low_reading_can_fit_the_ride_or_belong_to_another_sport(
    tmp_path, sport, kmh, watts, drop
):
    library = TrackLibrary(tmp_path / "tracks")
    library.ensure_folder()
    route = ride(kmh=kmh, hours=1, every=5)
    fixes = [
        replace(point, watts=watts, alt=1000 - drop * i / (len(route) - 1))
        for i, point in enumerate(route)
    ]
    keep(library, "day", fixes, sport)
    routes, _ = match_tracks(library, film(photos(fixes, 18)))
    [piece] = routes.pieces
    assert mean_power(piece.line) == pytest.approx(watts)


@pytest.mark.parametrize("kind", [SportFamily.RUN, SportFamily.RIDE])
@pytest.mark.parametrize("powered", [True, False])
def test_speed_and_the_best_effort_sensor_share_a_hilly_day(kind, powered):
    day = travelled(kind, [9, 15], hill=600, climb=600)
    [piece] = day.pieces
    at = np.linspace(0, 1, len(piece.line))
    line = replace(
        piece.line,
        hearts=125 + 45 * at,
        powers=180 + 45 * at if powered else piece.line.powers,
    )
    day = replace(day, pieces=(replace(piece, line=line),))

    graphs = {row.graph.what.value for row in rows(day) if row.graph}
    assert graphs == {"speed", "power" if powered else "heart"}


@pytest.mark.parametrize(
    ("watts", "uphill", "detail", "keep_power"),
    [
        (34, 34, "", False),
        (35, 35, "", True),
        (231, 231, "", True),
        (10, 340, "", True),
        (10, 35, "", False),
        (10, 0, "e_bike_mountain", True),
    ],
)
def test_a_fast_ride_needs_two_low_averages_and_no_credible_climb(
    watts, uphill, detail, keep_power
):
    # A two-minute ramp gains 60 m. Lifting a light rider and bike takes 319 W.
    [piece] = travelled(SportFamily.RIDE, [42], hours=1).pieces
    line = piece.line
    seconds = line.times - line.start
    line = replace(
        line,
        altitudes=100 + np.clip(seconds - 1200, 0, 120) / 2,
        powers=np.where((seconds >= 1200) & (seconds < 1320), uphill, watts).astype(float),
        zones=Zones("powers", (50.0, 10.0)),
    )
    out = power_for_map(line, "cycling", detail)

    if keep_power:
        assert out is line
    else:
        assert np.isnan(out.powers).all()
        assert out.zones is None
