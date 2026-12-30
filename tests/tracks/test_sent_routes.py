"""A film's routes as a render worker gets them: the lines a map shows, and nothing else."""

import json
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from immich_memories.tracks.line import Line
from immich_memories.tracks.routes import FilmRoutes, Role, RouteDay, RoutePiece, TrackPart
from immich_memories.tracks.rules import SportFamily
from immich_memories.tracks.sent_routes import received_routes, sent_routes
from tests.tracks.synthetic import LAT, LON, north

FIRST, SECOND = date(2024, 6, 1), date(2024, 6, 2)


def _day(when: date) -> RouteDay:
    start = datetime(when.year, when.month, when.day, 8, tzinfo=UTC)
    points = range(4)
    line = Line(
        np.array([(start + timedelta(minutes=n)).timestamp() for n in points]),
        np.array([north(300.0 * n) for n in points]),
        np.array([LON] * 4),
        np.array([100.0, np.nan, 104.0, 106.0]),
    )
    part = TrackPart("ride.gpx", 0.0, line.start, line.end)
    return RouteDay(when, (RoutePiece(when, line, part),), SportFamily.RIDE, 900.0, 6.0)


@pytest.fixture
def routes() -> FilmRoutes:
    return FilmRoutes(Role.HIGHLIGHTS, (_day(FIRST), _day(SECOND)))


def test_the_worker_draws_the_line_that_was_recorded(routes):
    sent = json.loads(json.dumps(sent_routes(routes, lambda _day: True), allow_nan=False))

    received = received_routes(sent)

    assert (received.role, [day.day for day in received.days]) == (routes.role, [FIRST, SECOND])
    for ours, theirs in zip(routes.days, received.days, strict=True):
        assert (theirs.metres, theirs.climb, theirs.sport) == (ours.metres, ours.climb, ours.sport)
        for name in ("times", "latitudes", "longitudes", "altitudes"):
            was, now = (getattr(day.pieces[0].line, name) for day in (ours, theirs))
            np.testing.assert_array_equal(now, was)


def test_only_the_days_a_map_shows_are_sent_and_no_file_name(routes):
    sent = sent_routes(routes, lambda day: day.day == SECOND)

    assert [day["day"] for day in sent["days"]] == [SECOND.isoformat()]
    assert "ride.gpx" not in json.dumps(sent)
    assert sent_routes(routes, lambda _day: False) is None


@pytest.mark.parametrize(
    "damage",
    [
        lambda sent: sent.pop("role"),
        lambda sent: sent["days"][0].pop("pieces"),
        lambda sent: sent["days"][0]["pieces"][0]["latitudes"].pop(),
        lambda sent: sent["days"][0]["pieces"][0].update(latitudes=[f"{LAT} north"] * 4),
    ],
    ids=["no-role", "no-pieces", "one-point-short", "words"],
)
def test_a_damaged_route_is_refused_without_naming_a_place(routes, damage):
    sent = sent_routes(routes, lambda _day: True)
    damage(sent)

    with pytest.raises(ValueError, match="can't be read") as refused:
        received_routes(sent)

    assert str(LAT) not in str(refused.value) and refused.value.__cause__ is None
