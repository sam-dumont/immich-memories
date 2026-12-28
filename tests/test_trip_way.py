"""Which part of a trip's recordings belongs on which of its maps."""

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.line import Line
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.routes import FilmRoutes, Role, RouteDay, RoutePiece, TrackPart
from immich_memories.tracks.rules import SportFamily
from immich_memories.tracks.trip_way import TripWay, trip_way

_NINE = datetime(2024, 6, 1, 9, tzinfo=UTC)
_WEST, _EAST = (50.0, 4.0), (50.0, 5.0)


def _recorded(start: datetime, hours: float, start_lon: float, end_lon: float) -> Line:
    minutes = round(hours * 60)
    return Line.of(
        (
            (start + timedelta(minutes=m)).timestamp(),
            # A bend to the north, which no straight line between the two places has.
            50.0 + 0.2 * np.sin(np.pi * m / minutes),
            start_lon + (end_lon - start_lon) * m / minutes,
            None,
        )
        for m in range(minutes + 1)
    )


def _trip(*lines: Line, role: Role = Role.CENTRE) -> TripWay:
    day = date(2024, 6, 1)
    pieces = tuple(
        RoutePiece(day, line, TrackPart(str(n), 0.0, line.start, line.end))
        for n, line in enumerate(lines)
    )
    ridden = RouteDay(
        day=day,
        pieces=pieces,
        sport=SportFamily.RIDE,
        metres=1.0,
        climb=None,
        length_by=Source.DOUBTFUL,
        timer=None,
    )
    return TripWay(FilmRoutes(role, (ridden,)))


def _at(hour: float) -> datetime:
    return _NINE + timedelta(hours=hour)


def test_a_move_shows_what_was_travelled_between_the_two_pictures() -> None:
    way = _trip(_recorded(_NINE, 8, 4.0, 5.0)).between(
        _at(1), (50.08, 4.125), _at(7), (50.08, 4.875)
    )

    assert way is not None
    (south, west), (north, east) = way.corners
    assert north == pytest.approx(50.2, abs=0.001)
    assert (west, east) == pytest.approx((4.125, 4.875), abs=0.001)
    assert south > 50.05


def test_a_walk_before_the_train_is_not_the_move() -> None:
    walk = _recorded(_NINE, 2, 4.0, 4.05)

    assert _trip(walk).between(_at(0), _WEST, _at(8), _EAST) is None


def test_a_move_nobody_recorded_or_without_a_time_shows_none() -> None:
    trip = _trip(_recorded(_NINE, 8, 4.0, 5.0))

    assert trip.between(_at(20), _WEST, _at(30), _EAST) is None
    assert trip.between(None, _WEST, _at(8), _EAST) is None


def test_the_opening_shows_every_recording_and_leaves_them_apart() -> None:
    trip = _trip(_recorded(_NINE, 2, 4.0, 4.2), _recorded(_NINE + timedelta(hours=5), 2, 4.6, 5.0))

    assert trip.whole is not None
    assert len(trip.whole.lines) == 2


@pytest.mark.parametrize(("role", "journey"), [(Role.CENTRE, True), (Role.HIGHLIGHTS, False)])
def test_only_a_journey_is_the_trip(role: Role, journey: bool) -> None:
    assert _trip(_recorded(_NINE, 2, 4.0, 4.2), role=role).is_the_trip is journey


def test_a_cut_without_recordings_has_no_way(tmp_path) -> None:
    assert trip_way(tmp_path, TrackLibrary(tmp_path / "tracks")) is None


def test_no_place_is_printed() -> None:
    assert "50." not in repr(_trip(_recorded(_NINE, 2, 4.0, 4.2)))
