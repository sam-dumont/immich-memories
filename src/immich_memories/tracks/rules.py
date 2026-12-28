"""Every number the track rules turn on, in one place.

They are starting points checked against one person's history and synthetic borders. Changing
one changes which outings a film gets, and nothing else in the app.
"""

from __future__ import annotations

from enum import StrEnum


class SportFamily(StrEnum):
    """What a distance is judged against: the same kilometres mean different days."""

    FOOT = "foot"
    RUN = "run"
    RIDE = "ride"
    SKI = "ski"
    OTHER = "other"
    MOTOR = "motor"


# A real route: shorter than this, a map says nothing the pictures don't.
ROUTE_M = {
    SportFamily.FOOT: 6_000.0,
    SportFamily.RUN: 10_000.0,
    SportFamily.RIDE: 20_000.0,
    SportFamily.SKI: 6_000.0,
    SportFamily.OTHER: 6_000.0,
}

# --- One outing in several recordings ---
# A break: the same sport goes on within this long, about where it stopped.
SAME_OUTING_S = 2 * 3600.0
SAME_OUTING_M = 500.0
# Two devices started and stopped a moment apart.
SAME_OUTING_OVERLAP_S = 300.0
# Longer than this is several days, however short the nights.
SAME_OUTING_MOST_S = 24 * 3600.0

# --- The days of a trip ---
# A first or last day with fewer pictures than this, and no recording, is a stray one's.
TRIP_DAY_PICTURES = 3

# --- The journey is the route (centre) ---
# A day that travels ends at least this far from where it started.
MOVES_ON_M = 5_000.0
# The next one starts where it ended, or within the part a watch that stopped early missed.
CARRIES_ON_M = 3_000.0
CARRIES_ON_SHARE = 0.25
CARRIES_ON_MOST_M = 15_000.0
# One day without a recording is a rest day; two break the journey.
REST_DAYS = 1
JOURNEY_DAYS = 3
JOURNEY_SHARE_OF_TRIP = 0.4
# Loop days are part of a journey as long as most of its days travel.
MOVING_SHARE = 0.6
# A train between two halves: each half travels on at least this many days by itself.
TRANSFER_SIDE_DAYS = 2

# --- A few outings of a holiday (highlights) ---
HIGHLIGHT_PICTURES = 20
# ...and this much of all the trip's pictures.
HIGHLIGHT_SHARE_OF_PICTURES = 0.05
# At least the middle of the person's own distances: no slow family rides, no short hops.
HIGHLIGHT_LENGTH_SHARE = 0.5
DAYS_PER_HIGHLIGHT = 4
MOST_HIGHLIGHTS = 3
# One of the very longest a person ever did needs fewer pictures and goes before the others.
VERY_LONG_SHARE = 0.985
VERY_LONG_PICTURES = 6
# With fewer recordings than this, nobody can say what the top 1.5% are.
ENOUGH_FOR_VERY_LONG = 50
# How an outing's length above the person's middle, and being one of the longest, weigh against
# the (logarithm of the) number of pictures.
LENGTH_WEIGHT = 2.0
VERY_LONG_WEIGHT = 2.0
# An event with a day before and after: the stay is about the event.
EVENT_STAY_DAYS = 3

# --- One day that stood out (single outing) ---
SINGLE_PICTURES = 25
# A month has room for one, a year for three; more would turn them into a habit.
DAYS_PER_SINGLE = 120
MOST_SINGLES = 3
# Spread over the film: two in the same weeks are one too many.
SINGLES_APART_DAYS = 60
# "Long" is longer than this share of the person's own outings in that sport...
LONG_SHARE = 0.9
# ...once there are enough of them to say; until then, longer than this.
ENOUGH_HISTORY = 10
LONG_WITHOUT_HISTORY_M = {
    SportFamily.FOOT: 15_000.0,
    SportFamily.RUN: 20_000.0,
    SportFamily.RIDE: 80_000.0,
    SportFamily.SKI: 20_000.0,
    SportFamily.OTHER: 20_000.0,
}
HIGH_CLIMB_M = 300.0
# No other outing before the film came this near.
NEW_PLACE_M = 25_000.0
# The same loop this many times is a routine, however long it is.
ROUTINE_TIMES = 5
ROUTINE_PLACE_M = 1_000.0
ROUTINE_LENGTH_SHARE = 0.15

# --- Events ---
EVENT_AROUND_S = 2 * 3600.0
EVENT_PICTURES = 10
EVENT_SHARE = 0.1
EVENT_PICTURES_ALONE = 15
# Enough by itself: this many pictures of the outing by somebody else's camera, some of them tied
# to it by their time or place, and the film's person recognised.
EVENT_FOREIGN_PICTURES = 10
EVENT_FOREIGN_SOLID = 6
# With fewer of the pictures described than this, nobody looked: that is no "no".
EVENT_PREPARED_SHARE = 0.5
EVENT_M = {SportFamily.RUN: 4_800.0, SportFamily.RIDE: 20_000.0}
# A watch measures a course too long far more often than too short.
EVENT_SHORT_BY = 0.005
EVENT_LONG_BY = 0.06

# --- Whose camera ---
# A camera of the household was used on this many different days.
HOUSEHOLD_CAMERA_DAYS = 20

# --- Pictures with a time nobody can trust ---
# Export times come up to five hours late.
OFFICIAL_AROUND_S = 5 * 3600.0
OFFICIAL_NEAR_M = 150.0
# The village where a route starts is part of the day; the next one is not.
OWN_REACH_M = 2_000.0
EVENT_ENDS_M = 600.0
# More pictures in one minute than this, or further apart, and the minute is an export's.
ONE_MINUTE_PICTURES = 10
ONE_MINUTE_M = 1_000.0

# Faster than this on average, whatever the label says, something else did the work.
MOTOR_KMH = 60.0
FOOT_MOST_KMH = 25.0
