"""The recorded way on a trip's satellite maps: how much of it, where, and never far off frame."""

import numpy as np
import pytest

from immich_memories.titles.map_way import MapWay

_SIZE = (192, 108)
_GROUND = (20, 60, 30)


def _way(*lines: list[tuple[float, float]]) -> MapWay:
    return MapWay(tuple((np.array(line)[:, 0], np.array(line)[:, 1]) for line in lines))


def _as_pixels(lats, lons):
    """Latitude 0 to 108 down the frame, longitude 0 to 192 across it."""
    return np.asarray(lons, float), np.asarray(lats, float)


def _drawn(way: MapWay, share: float = 1.0) -> np.ndarray:
    frame = np.full((_SIZE[1], _SIZE[0], 3), _GROUND, np.uint8)
    way.draw(frame, _as_pixels, share)
    return np.any(frame != _GROUND, axis=2)


def test_the_whole_way_is_drawn_where_it_went() -> None:
    drawn = _drawn(_way([(50, 20), (50, 100), (90, 100)]))

    assert drawn[50, 25] and drawn[50, 95] and drawn[85, 100]
    assert not drawn[70, 40]


@pytest.mark.parametrize(("share", "reached"), [(0.25, 60), (0.5, 100), (0.75, 140)])
def test_a_way_grows_from_its_start(share: float, reached: int) -> None:
    drawn = _drawn(_way([(50, 20), (50, 180)]), share)

    assert drawn[50, reached - 5]
    assert not drawn[50, reached + 6]


def test_nothing_is_drawn_before_the_start_and_the_frame_stays_the_same() -> None:
    assert not _drawn(_way([(50, 20), (50, 180)]), 0.0).any()


def test_two_recordings_stay_apart() -> None:
    drawn = _drawn(_way([(50, 10), (50, 60)], [(50, 120), (50, 180)]))

    assert drawn[50, 30] and drawn[50, 150]
    assert not drawn[50, 90]


def test_a_way_far_beyond_the_frame_still_crosses_it_in_the_right_place() -> None:
    drawn = _drawn(_way([(50, -4_000_000), (50, -100), (50, 400), (9_000_000, 400)]))

    assert drawn[50].all()
    assert not drawn[70].any()


def test_a_way_out_of_sight_leaves_the_frame_alone() -> None:
    assert not _drawn(_way([(5000, 5000), (5000, 9000)])).any()


def test_two_ways_are_told_apart_and_no_place_is_printed() -> None:
    one, other = _way([(50.123, 20.456), (50, 100)]), _way([(50.124, 20.456), (50, 100)])

    assert one.key != other.key
    assert one.key == _way([(50.123, 20.456), (50, 100)]).key
    assert "50.12" not in repr(one)
