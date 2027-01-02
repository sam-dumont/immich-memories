"""Saved and live previews place the same cards as assembly."""

from dataclasses import replace
from pathlib import Path

from immich_memories.processing import slot_timing
from immich_memories.processing.assembly_config import AssemblyClip, TitleScreenSettings
from immich_memories.processing.timeline_budget import TimelinePlan
from immich_memories.processing.timeline_preview import preview_timeline


def test_the_title_and_ending_hold_less_of_the_clips_they_play():
    """The film the preview promises is the one assembly renders.

    A content-backed title plays its first clip's opening half-second in slow
    motion, and the ending the last clip's closing second, so those clips hold
    that much less on screen.
    """
    clips = [
        AssemblyClip(Path(), 4, date=f"{year}-01-01", asset_id=str(year)) for year in (2023, 2024)
    ]
    plan = TimelinePlan(30, 20, 10, 3, 5, 2, 1)
    starts, seconds = preview_timeline(
        clips, plan, TitleScreenSettings(divider_mode="year"), "cut", 0.5
    )
    assert starts == {"2023": (3, 3.5), "2024": (8.5, 3.0)}
    assert seconds == 16.5


def test_trip_map_and_location_card_use_real_source_places():
    clips = [
        AssemblyClip(Path(), 4, asset_id="a", latitude=0, longitude=0, location_name="A"),
        AssemblyClip(Path(), 4, asset_id="b", latitude=1, longitude=0, location_name="B"),
    ]
    plan = TimelinePlan(30, 20, 10, 3, 5, 2, 1)
    starts, seconds = preview_timeline(
        clips, plan, TitleScreenSettings(memory_type="trip"), "crossfade", 0.5
    )
    # A map intro shows no clip, so only the ending borrows.
    assert starts == {"a": (2.5, 4), "b": (7.5, 3.0)}
    assert seconds == 15.5


def test_a_map_trip_previews_its_flights_at_their_own_length():
    """The intro flies from home and each card from the last place: both run 6 to 8 s."""
    from immich_memories.processing.map_move_timing import MapMoveTiming

    north, south = (48.86, 2.35), (45.76, 4.84)
    clips = [
        AssemblyClip(
            Path(), 4, asset_id="a", latitude=north[0], longitude=north[1], location_name="A"
        ),
        AssemblyClip(
            Path(), 4, asset_id="b", latitude=south[0], longitude=south[1], location_name="B"
        ),
    ]
    titles = TitleScreenSettings(
        memory_type="trip",
        map_tiles=True,
        trip_locations=[north, south],
        trip_title_text="A WEEK SOUTH",
        home_lat=50.85,
        home_lon=4.35,
    )
    plan = TimelinePlan(30, 20, 10, 3, 5, 2, 1)
    timing = MapMoveTiming()
    intro = timing.intro_seconds((50.85, 4.35), [north, south])
    card = timing.seconds_between(north, south)

    starts, seconds = preview_timeline(clips, plan, titles, "cut", 0.5)

    assert starts["a"][0] == intro
    assert seconds == intro + 4 + card + 3.0 + 5


def test_shots_that_share_a_slot_share_its_start_and_its_hold(monkeypatch):
    """A shared slot (#2468) plays its shots at once, for the time the render gives it."""
    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", "none")
    clips = [
        AssemblyClip(Path(), length, date="2024-01-01", asset_id=asset_id)
        for asset_id, length in (("a", 4), ("b", 3), ("c", 2), ("d", 4))
    ]
    plan = TimelinePlan(30, 20, 10, 3, 5, 2, 1)
    titles = TitleScreenSettings(enabled=False, divider_mode="none")

    _, one_by_one = preview_timeline(clips, plan, titles, "cut", 0.5)
    starts, seconds = preview_timeline(clips, plan, titles, "cut", 0.5, [("b", "c")])

    assert starts["b"] == starts["c"] == (starts["a"][0] + starts["a"][1], 3)
    assert starts["d"][0] == starts["b"][0] + 3
    assert seconds == one_by_one - 2

    photos = [replace(clip, is_photo=True) for clip in clips]
    # Three photos to look at: the longest one's 4 s, and a quarter of the others' 3 and 2 s.
    starts, _ = preview_timeline(photos, plan, titles, "cut", 0.5, [("b", "c", "d")])
    assert starts["b"] == starts["d"] == (starts["a"][0] + starts["a"][1], 5.25)


def test_a_full_film_makes_room_for_the_cards_and_shared_screen_in_its_ten_minutes():
    # A saved cut with effects: its groups brought it up to 600 s before the cards.
    clips = [AssemblyClip(Path(), 4, asset_id=str(i), is_photo=True) for i in range(151)]
    plan = TimelinePlan(600, 600, 7.5, 3.5, 4, 2, 0)
    titles = TitleScreenSettings(divider_mode="none")
    slots = [("1", "2")]
    starts, seconds = preview_timeline(clips, plan, titles, "cut", 0.5, slots)
    assert 599.99 <= seconds <= 600
    assert len(starts) == 151
    assert starts["0"][0] == 3.5
    assert starts["1"] == starts["2"]
    assert starts["1"][1] >= 5
    assert sum(starts["150"]) + 4 <= 600

    # Fades already make this film fit. Likewise a longer explicit request.
    _, faded = preview_timeline(clips, plan, titles, "crossfade", 0.5, slots)
    _, longer = preview_timeline(
        clips, replace(plan, target_duration=900), titles, "cut", 0.5, slots
    )
    assert faded < 550
    assert longer > 600
