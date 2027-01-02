"""How long the map of a route takes, part by part, and how fast it goes."""

__all__ = [
    "ALL_OF_IT_SECONDS",
    "CLOSEST_M",
    "FLIGHT_SECONDS",
    "FOLLOWED",
    "MAP_SECONDS",
    "PIECE_RIDES_SECONDS",
    "PICTURE_GROWS_SECONDS",
    "PICTURE_STANDS_SECONDS",
    "READ_SECONDS",
    "SHORTEST_SECONDS",
    "TOLD_AT_MOST",
    "WAIT_SECONDS",
    "piece_rides",
    "piece_seconds",
]

# A shot takes this long from the whole frame to its place on the map, or back.
FLIGHT_SECONDS = 1.5
# Then the marker rides all of the way, slowly enough to follow.
ALL_OF_IT_SECONDS = 7.5
# Then it stands still, for one thing to be read.
SHORTEST_SECONDS = 2 * FLIGHT_SECONDS + ALL_OF_IT_SECONDS + 2.5
# In a film about the outing the whole of it is looked at for longer.
MAP_SECONDS = SHORTEST_SECONDS + 2.0
# A map that comes back through the film rides a piece of the way each time: this long, and longer
# the more of the way it is.
PIECE_RIDES_SECONDS, _ALL_OF_IT_MORE = 3.0, 12.0
# There the marker also waits this long where something is told of a part of the way.
READ_SECONDS = 2.0
# A picture taken on the way comes out of its place, is looked at and goes back, and the marker waits
# for it that long. The map is that much longer: nothing on it gets any faster.
PICTURE_GROWS_SECONDS, PICTURE_STANDS_SECONDS = 0.55, 2.5
WAIT_SECONDS = PICTURE_STANDS_SECONDS + 2 * PICTURE_GROWS_SECONDS
# A camera that follows the marker shows about this last part of the way.
FOLLOWED = 0.1
# The kinds of ground and the parts of a way one map points out: more go by unread.
TOLD_AT_MOST = 3
# The metres a frame's width covers at the closest.
CLOSEST_M = 2_500.0


def piece_rides(share: float) -> float:
    """The seconds the marker rides this share of the way on a map that comes back."""
    return PIECE_RIDES_SECONDS + share * _ALL_OF_IT_MORE


def piece_seconds(share: float, *, last: bool) -> float:
    """What a piece of a map that comes back takes. The next shot opens as the marker arrives; the
    last piece stands still with the whole way."""
    still = MAP_SECONDS - ALL_OF_IT_SECONDS - 2 * FLIGHT_SECONDS if last else 0.0
    return 2 * FLIGHT_SECONDS + piece_rides(share) + still
