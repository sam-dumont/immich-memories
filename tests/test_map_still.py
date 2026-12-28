"""The still map of a trip whose home nobody named: every stop with its name, and the title on it.

The satellite is one colour here, so nothing asks a tile server."""

from __future__ import annotations

import math
from itertools import combinations
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image

from immich_memories.config import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_settings import build_title_settings
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.map_move_timing import StillMapTiming
from immich_memories.titles.generator import TitleScreenConfig
from immich_memories.titles.map_pins import touch
from immich_memories.titles.map_still import main_stops, still_map
from immich_memories.titles.trip_service import TripService
from immich_memories.titles.trip_stops import Stay, stays

STOPS = [(50.0, 10.0), (54.0, 11.0), (58.0, 6.0)]
NAMES = ["Lakeside, Nowhere", "Midtown, Nowhere", "Hillfoot, Nowhere"]


@pytest.fixture(autouse=True)
def plain_land(monkeypatch):
    # WHY: the tiles are another host's.
    monkeypatch.setattr(
        "immich_memories.titles.map_view.CachedStaticMap.render",
        lambda self, **_kw: Image.new("RGB", (self.width, self.height), (120, 140, 90)),
    )


def _map(names=NAMES):
    return still_map(STOPS, names, (960, 540), None)


def _pictures(timing, fps=10) -> list[np.ndarray]:
    frames = _map().frames("NINE DAYS", timing, fps, "white")
    return [np.frombuffer(frame, np.uint8).reshape(540, 960, 3).astype(int) for frame in frames]


def _drawn(picture, land) -> int:
    return int((np.abs(picture.astype(int) - land.astype(int)).max(axis=2) > 60).sum())


def test_every_stop_and_every_name_stands_on_it():
    bare = _map(["", "", ""])
    alone = bare.with_stops([1, 1, 1])
    assert _drawn(alone, bare.land) > 200
    for number in range(3):
        named = _map([NAMES[k] if k == number else "" for k in range(3)])
        assert _drawn(named.with_stops([1, 1, 1]), alone) > 100


def test_the_title_stands_alone_and_the_stops_come_once_it_is_gone():
    timing = StillMapTiming.of(3)
    pictures, drawn = _pictures(timing), _map()

    def of_stop(number, picture):
        box = drawn.spots[number].box
        part = slice(int(box.top), int(box.bottom)), slice(int(box.left), int(box.right))
        return _drawn(picture[part], drawn.land[part])

    assert len(pictures) == round(timing.seconds * 10)
    assert _drawn(pictures[12], drawn.land) > 1000
    # The title is gone, and no stop is there yet.
    assert _drawn(pictures[25], drawn.land) == 0
    # One after the other, in the order of the trip.
    assert of_stop(0, pictures[32]) > 50 and of_stop(2, pictures[32]) == 0
    assert all(of_stop(number, pictures[-1]) > 50 for number in range(3))
    assert (pictures[-1] == pictures[-15]).all()


def test_the_stops_come_in_the_rhythm_of_the_trip():
    timing = StillMapTiming.of(3, [100.0, 200.0, 500.0])

    assert timing.comes == pytest.approx((0.0, 0.25, 1.0))
    starts, early, half, there = (
        timing.shown(1, timing.title_seconds + 0.25 + at) for at in (0.0, 0.1, 0.25, 0.5)
    )
    assert (starts, half, there) == pytest.approx((0, 0.5, 1))
    assert early < 0.1


@pytest.mark.parametrize("arrivals", [[], [5.0, 5.0, 5.0], [1.0, 2.0]])
def test_without_the_times_of_the_trip_they_come_evenly(arrivals):
    assert StillMapTiming.of(3, arrivals).comes == pytest.approx((0.0, 0.5, 1.0))


@pytest.mark.parametrize(
    ("places", "seconds"), [(1, 5.0), (2, 5.5), (3, 6.0), (10, 9.5), (36, 9.5)]
)
def test_few_stops_take_less_time_and_many_no_more_than_five_seconds(places, seconds):
    assert StillMapTiming.of(places).seconds == pytest.approx(seconds)


def test_the_trip_stays_where_a_shot_was_taken_until_the_next_one():
    shots = [(50.1, 10.0, 30.0), (54.0, 11.1, 90.0), (50.0, 10.1, 10.0), (50.0, 10.0, 95.0)]

    assert stays(STOPS, shots) == [(10.0, 80.0, 3), (90.0, 5.0, 1), (math.inf, 0.0, 0)]


# Three villages beside each other, and one far from them.
VALLEY = [(50.0, 10.0), (50.0, 10.05), (50.05, 10.0), (58.0, 6.0)]


def _kept(names, seconds, stops=VALLEY, size=(1920, 1080), shots=(1, 1, 1, 1)):
    been = [
        Stay(float(at), float(long), many)
        for at, (long, many) in enumerate(zip(seconds, shots, strict=True))
    ]
    return main_stops(stops, names, been, size)


def test_of_stops_whose_names_would_touch_the_longest_stay_stands_for_all():
    groups = _kept(["Uphill", "Downhill", "Midhill", "Faraway"], [10, 90, 20, 5])

    assert sorted(groups) == [(1, 2, 0), (3,)]


def test_the_same_place_twice_counts_as_one_stay():
    groups = _kept(["Uphill", "Downhill", "Uphill", "Faraway"], [30, 50, 40, 5])

    assert sorted(groups) == [(2, 0, 1), (3,)]


def test_pictures_only_decide_between_stays_of_the_same_length():
    names = ["Uphill", "Downhill", "Midhill", "Faraway"]

    assert _kept(names, [10, 10, 10, 10], shots=(1, 2, 3, 1))[0][0] == 2
    assert _kept(names, [10, 11, 10, 10], shots=(1, 2, 3, 1))[0][0] == 1


def test_stops_far_from_each_other_all_stay():
    stops = [(50.0, 10.0), (54.0, 11.0), (58.0, 6.0), (60.0, 20.0), (48.0, 2.0)]
    names = ["One", "Two", "Three", "Four", "Five"]

    assert len(_kept(names, [1, 2, 3, 4, 5], stops, shots=[1] * 5)) == 5


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920), (1080, 1080)])
def test_no_name_touches_another_on_a_crowded_map(size):
    stops = [(50 + n * 0.31 % 3, 10 + n * 0.57 % 4) for n in range(40)]
    names = [f"Village number {n}" for n in range(40)]
    groups = _kept(names, range(40), stops, size, [1] * 40)
    spots = still_map(stops, names, size, None, [group[0] for group in groups]).spots

    assert 5 < len(groups) < 40
    assert not any(touch(one.box, other.box) for one, other in combinations(spots, 2))
    assert sorted(stop for group in groups for stop in group) == list(range(40))


# A video says in one place when it was taken, a photo in another (`render_single_photo`).
@pytest.mark.parametrize("says_when", ["captured_at", "date"])
def test_a_film_plans_its_map_with_the_stops_that_have_room(says_when):
    def shot(place, name, day):
        return AssemblyClip(
            Path("a.mp4"), 4.0, latitude=place[0], longitude=place[1], location_name=name,
            **{says_when: f"2024-07-{day:02}T10:00:00+00:00"},
        )  # fmt: skip

    def planned(**home):
        params = GenerationParams(
            clips=[], output_path=Path("film.mp4"), memory_type="trip", output_orientation="landscape",
            config=Config(network={"map_tiles": True, "geocoding": False}),
            memory_preset_params={"location_name": "Away", **home},
        )  # fmt: skip
        names = ["Uphill", "Downhill", "Midhill", "Faraway", "Faraway"]
        shots = zip([*VALLEY, VALLEY[-1]], names, [1, 2, 6, 7, 9], strict=True)
        return build_title_settings(params, params.config, [shot(*each) for each in shots])

    titles = planned()
    assert titles.trip_locations[:3] == VALLEY[:3]
    # The valley comes when the trip gets to it, and stands where it was longest.
    assert titles.trip_still.stops == (1, 3)
    assert titles.trip_still.comes == pytest.approx((0.0, 0.5))
    # A film that knows its home flies there as before.
    assert planned(home_lat=45.0, home_lon=3.0).trip_still is None


@pytest.mark.parametrize("allowed", [True, False])
def test_the_ground_of_a_map_is_kept_beside_the_apps_cache_and_only_with_map_tiles(allowed):
    config = Config(network={"map_tiles": allowed})
    shots = [AssemblyClip(Path("a.mp4"), 4.0, latitude=50.0, longitude=10.0, location_name="Away")]
    params = GenerationParams(
        clips=[], output_path=Path("film.mp4"), config=config, memory_type="trip",
        memory_preset_params={"location_name": "Away", "home_lat": 45.0, "home_lon": 3.0},
    )  # fmt: skip

    ground = build_title_settings(params, config, shots).map_ground

    assert ground == (config.cache.cache_path / "map-ground" if allowed else None)


@pytest.mark.parametrize("graphics_card", [True, False])
def test_a_trip_without_a_home_opens_on_it(tmp_path, monkeypatch, graphics_card):
    written = []
    # WHY: the frames are what this is about, not FFmpeg.
    monkeypatch.setattr(
        "immich_memories.titles.map_animation.encode_map_frames",
        lambda frames, *_rest: written.extend(frames()),
    )
    timing = StillMapTiming.of(3, [0.0, 1.0, 5.0])
    config = TitleScreenConfig(resolution="720p", fps=10)

    screen = TripService(
        config, MagicMock(use_gpu=graphics_card), tmp_path
    ).generate_trip_map_screen(STOPS, "NINE DAYS", location_names=NAMES, still=timing)

    assert screen.duration == timing.seconds == 6.0
    assert len(written) == 60
