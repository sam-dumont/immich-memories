"""Who is asked about a way, and how many maps it would like."""

from __future__ import annotations

import pytest

from immich_memories.config.loader import Config
from immich_memories.route_map import facts
from immich_memories.route_map.roads import Road
from immich_memories.tracks.film import Outing
from immich_memories.tracks.rules import SportFamily
from tests.route_map.scenes import winding

OUTING = Outing((winding(40),), SportFamily.RIDE)


@pytest.fixture
def config():
    config = Config()
    config.network.map_tiles = True
    config.network.overpass_url = "http://roads.test/api/interpreter"
    return config


@pytest.fixture
def asked(monkeypatch):
    addresses = []

    def roads(address, line, _folder):
        addresses.append(address)
        return [Road("sett", line.latitudes, line.longitudes)]

    # WHY: it would open a connection.
    monkeypatch.setattr(facts, "roads_around", roads)
    return addresses


def test_the_whole_route_comes_first_and_then_each_thing_worth_telling(config, asked):
    assert facts.map_lengths(OUTING, config) == (14.0, 8.5)
    assert facts.map_lengths(None, config) == ()
    assert len(asked) == 1


def test_nobody_is_asked_without_an_address_with_maps_off_or_in_privacy_mode(config, asked):
    off = config.model_copy(deep=True)
    off.network.map_tiles = False

    assert facts.map_lengths(OUTING, facts.asking_nobody(config)) == (14.0,)
    for settings in (Config(), off):
        assert facts.map_lengths(OUTING, settings) == ()
    assert asked == []
    assert config.network.overpass_url and config.network.map_tiles
