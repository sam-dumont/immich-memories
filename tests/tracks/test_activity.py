"""How somebody moved: the file's own word first, whatever it is, then the speed."""

from __future__ import annotations

import pytest
from fitdecode.profile import FIELD_TYPES

from immich_memories.tracks.activity import KINDS, kind_of_travel
from immich_memories.tracks.reading import read_track
from immich_memories.tracks.rules import SportFamily
from tests.tracks.synthetic import gpx, ride

FOOT, RUN, RIDE, SKI, OTHER = (
    SportFamily.FOOT,
    SportFamily.RUN,
    SportFamily.RIDE,
    SportFamily.SKI,
    SportFamily.OTHER,
)
OFFICIAL = set(FIELD_TYPES["sport"].enum.values())


def test_every_sport_with_a_kind_is_on_the_official_list():
    placed = [name for names in KINDS.values() for name in names]

    assert set(placed) <= OFFICIAL
    assert len(placed) == len(set(placed))


@pytest.mark.parametrize("sport", sorted(OFFICIAL))
def test_every_official_sport_has_a_kind(sport):
    assert kind_of_travel([sport, "generic"], 20.0) in {FOOT, RUN, RIDE, SKI, OTHER}


@pytest.mark.parametrize(
    ("written", "kind"),
    [
        ("Trail Run", RUN), ("walking", FOOT), ("Hike", FOOT), ("road_biking", RIDE),
        ("mountain_biking", RIDE), ("MountainBikeRide", RIDE), ("Handcycle", RIDE),
        ("hand_cycling", RIDE), ("InlineSkate", RIDE), ("Skateboard", RIDE), ("Ride", RIDE),
        ("resort_skiing_snowboarding", SKI), ("snowboard", SKI),
        ("motorbike", OTHER), ("Motorcycle", OTHER), ("driving", OTHER), ("sail", OTHER),
        ("kayaking", OTHER), ("open_water_swimming", OTHER),
        # Says nothing, or two things at once.
        ("NordicSki", OTHER), ("train", OTHER), ("Velomobile", OTHER), ("9", OTHER),
        ("", OTHER), ("zzgrub", OTHER), ("Other", OTHER), ("course \u00e0 pied", OTHER),
    ],
)  # fmt: skip
def test_a_files_own_word_goes_to_the_sport_it_resembles(written, kind):
    _, [recording] = read_track(gpx(ride(hours=1), sport=written))

    assert kind_of_travel((recording.sport, recording.detail), 18.0) is kind


def test_the_second_word_counts_when_the_first_says_nothing():
    assert kind_of_travel(("generic", "hand_cycling"), 18.0) is RIDE
    assert kind_of_travel(("cycling", "mountain"), 18.0) is RIDE


@pytest.mark.parametrize(
    ("said", "kmh", "kind"),
    [
        ("", 4.5, FOOT), ("zzgrub", 8.0, FOOT), ("", 8.5, OTHER), ("", 90, OTHER),
        ("walking", 90, OTHER), ("running", 26, OTHER), ("cycling", 90, OTHER),
        ("cycling", 5, RIDE), ("kayaking", 5, OTHER), ("snowboarding", 30, SKI),
    ],
)  # fmt: skip
def test_the_speed_decides_where_no_word_does_or_the_word_cant_be_right(said, kmh, kind):
    assert kind_of_travel([said], kmh) is kind
