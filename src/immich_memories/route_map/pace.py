"""How long the map of a route takes, part by part, and how fast it goes."""

__all__ = [
    "ALL_OF_IT_SECONDS",
    "CLOSEST_M",
    "FLIGHT_SECONDS",
    "MAP_SECONDS",
    "SHORTEST_SECONDS",
    "TRAVEL_SECONDS",
    "WHOLE_AT_LEAST_SECONDS",
    "WIDTHS_A_SECOND",
]

# A shot takes this long from the whole frame to its place on the map, or back.
FLIGHT_SECONDS = 1.5
# Then the marker rides, across so much of the frame's width a second.
TRAVEL_SECONDS = 3.0
WIDTHS_A_SECOND = 0.5
# Then it stands still, for what it tells to be read.
_ONE_THING_SECONDS = 2.5
SHORTEST_SECONDS = 2 * FLIGHT_SECONDS + TRAVEL_SECONDS + _ONE_THING_SECONDS
# On the map of the whole route the marker rides all of it, slowly enough to follow.
ALL_OF_IT_SECONDS = 7.5
WHOLE_AT_LEAST_SECONDS = 2 * FLIGHT_SECONDS + ALL_OF_IT_SECONDS + _ONE_THING_SECONDS
MAP_SECONDS = WHOLE_AT_LEAST_SECONDS + 1.0
# The metres a frame's width covers at the closest: nearer, the ground has nothing more to show.
CLOSEST_M = 2_500.0
