"""Names of ranked road sections on crowded routes."""

import numpy as np

from immich_memories.route_map.painter import Place, Said
from immich_memories.titles.map_pins import clear_of, spot_of
from tests.route_map.scenes import across, drawn
from tests.route_map.test_painter import SAID, painter


def _sector(on, name, metre):
    x, y = on.at(metre)
    marker = Place(name, metre, float(x), float(y))
    return marker._replace(others=(marker._replace(quiet=True),))


def test_three_ranked_sectors_do_not_use_up_the_two_towns():
    route = across()
    sectors = [
        _sector(route, name, route.length * at)
        for name, at in (("The Ridge", 0.2), ("Ford", 0.5), ("The Mill", 0.8))
    ]
    one = painter((1280, 720), Said(places=sectors), on=route, starts=0, ends=1, tilted=False)
    assert one.told == {sector.name for sector in sectors}
    assert [pin.name for pin in one._pins] == [sector.name for sector in sectors]


def test_an_extra_gap_clears_the_parallel_roads_without_moving_the_pin():
    route = drawn([-8000, 8000, 8000, -8000, -8000, 8000], [450, 450, -450, -450, 0, 0])
    sector = _sector(route, "Forest Crossing", route.length - 8000)
    said = Said(SAID.rows, SAID.credit, places=[sector])
    one = painter((1920, 1080), said, on=route, starts=0, ends=1, tilted=False)
    assert one.told == {sector.name}
    [pin] = one._pins
    lens = one._lens(one._at_rest())
    at = one._standing(lens, [sector])[0]
    spot = spot_of(pin, at, one.size)
    assert spot is not None and np.array_equal(spot.at, at)
    assert spot.font.size == 56
    assert clear_of(spot.box, one._block.box, one.size) == 1
    way, _ = one._placed(lens, np.linspace(0, route.length, 8000))
    left, top, right, bottom = spot.letters
    off = np.maximum(way - (right, bottom), (left, top) - way).max(axis=1)
    assert off.min() > 10
    assert one.ride.poses[-1].heading == 0


def test_two_nearby_sectors_can_take_opposite_sides_of_the_way():
    route = across()
    sectors = [
        _sector(route, "The Rocky Forest", route.length * 0.5),
        _sector(route, "The Western Path", route.length * 0.38),
    ]
    one = painter(said=Said(places=sectors), on=route, starts=0, ends=1, tilted=False)
    assert one.told == {sector.name for sector in sectors}
    lens = one._lens(one._at_rest())
    spots = [
        spot_of(pin, one._standing(lens, [one._named[pin.name]])[0], one.size) for pin in one._pins
    ]
    assert clear_of(spots[0].box, spots[1].box, one.size) == 1
