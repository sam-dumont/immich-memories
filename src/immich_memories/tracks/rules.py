"""Every number the track rules turn on, in one place.

Whether an outing stands out is a comparison with the same person's others and with the other days
of the film (`standing_out`), so none of them is a distance or a height somebody has to reach.
"""

from __future__ import annotations

from enum import StrEnum


class SportFamily(StrEnum):
    """How somebody moved, by what a map can tell of it (`activity`)."""

    FOOT = "foot"
    RUN = "run"
    # On wheels, skates, skis or a horse, at one's own pace.
    RIDE = "ride"
    # Downhill, with something that brings you up.
    SKI = "ski"
    # Any other way, and one that nobody can tell.
    OTHER = "other"


# --- How somebody moved ---
# No faster than this is a walk, when the file doesn't say what it was.
WALKS_KMH = 8.0
# Faster than this on average the file's word can't be right: on foot, and in any other way.
FOOT_MOST_KMH = 25.0
MOST_KMH = 60.0
# How fast somebody can go for a stretch, even downhill.
TOP_KMH = {
    SportFamily.FOOT: 45.0,
    SportFamily.RUN: 45.0,
    SportFamily.RIDE: 130.0,
    SportFamily.SKI: 160.0,
}

# --- One outing in several recordings ---
# A break: the same sport goes on within this long, about where it stopped.
SAME_OUTING_S = 2 * 3600.0
SAME_OUTING_M = 500.0
# Two devices started and stopped a moment apart.
SAME_OUTING_OVERLAP_S = 300.0
# Longer than this is several days, however short the nights.
SAME_OUTING_MOST_S = 24 * 3600.0
# How much longer, faster and harder a race has to be to leave out a warm-up or the ride home.
RACE_LENGTH_RATIO = 1.1
RACE_SPEED_RATIO = 1.2
RACE_EFFORT_RATIO = 1.05
EFFORT_READINGS = 30

# --- The days of a trip ---
# A first or last day with fewer pictures than this, and no recording, is a stray one's.
TRIP_DAY_PICTURES = 3

# --- The journey is the route (centre) ---
# A day that travels ends further from its start than this share of the way it went, and the next
# one starts nearer to that end than this share of it.
TRAVELS_SHARE = 0.25
# One day without a recording is a rest day; two break the journey.
REST_DAYS = 1
JOURNEY_DAYS = 3
JOURNEY_SHARE_OF_TRIP = 0.4
# Loop days are part of a journey as long as most of its days travel.
MOVING_SHARE = 0.6
# A train between two halves: each half travels on at least this many days by itself.
TRANSFER_SIDE_DAYS = 2
# An event with a day before and after: the stay is about the event.
EVENT_STAY_DAYS = 3

# --- The outings that stood out ---
# The average of four shares, from 0 to 1, that an outing needs (`standing_out`)...
BAR = 2 / 3
# ...or the share that nothing ordinary about one more may be under, when it adds something: it isn't
# among their shortest third, nor done more than twice before, nor one of more than three alike.
ORDINARY = 1 / 3
STOOD_OUT_MOST = 3
# Metres up for a metre of way: this much apart is another landscape.
OTHER_LANDSCAPE = 0.025
# Outings compare with those up to so many times as fast or as slow.
SIMILAR_SPEED = 1.5
# "Long" and "high" are more than this share of the person's own.
LONG_SHARE = 0.9
# The same route: about as long, between about the same places.
SAME_ROUTE_M = 1_000.0
SAME_ROUTE_LENGTH_SHARE = 0.15

# --- An outing on a requested date ---
DAY_PICTURE_SHARE = 0.5
DAY_LENGTH_RANK = 0.5
# Without another recording to compare with, every distance ranks halfway.
DAY_ON_FOOT_M = 3_000.0
DAY_OTHER_M = 10_000.0

# --- Events ---
EVENT_AROUND_S = 2 * 3600.0
EVENT_PICTURES = 10
EVENT_SHARE = 0.1
EVENT_PICTURES_ALONE = 15
# What shows an event lies along this much of the way: on one spot of it stands a spectator.
EVENT_ALONG_SHARE = 0.5
# Enough by itself: this many pictures of the outing by somebody else's camera, some of them tied
# to it by their time or place, and the film's person recognised.
EVENT_FOREIGN_PICTURES = 10
EVENT_FOREIGN_SOLID = 6
# With fewer of the pictures described than this, nobody looked: that is no "no".
EVENT_PREPARED_SHARE = 0.5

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
