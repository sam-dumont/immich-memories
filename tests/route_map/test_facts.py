"""Who is asked about a way."""

from __future__ import annotations

import pytest

from immich_memories.config.loader import Config
from immich_memories.route_map import facts
from immich_memories.route_map.roads import Road
from immich_memories.tracks.rules import SportFamily
from tests.route_map.scenes import winding

WAY = (winding(40),)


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
        half = len(line) // 2
        return [Road("sett", line.latitudes[:half], line.longitudes[:half])]

    # WHY: it would open a connection.
    monkeypatch.setattr(facts, "roads_around", roads)
    return addresses


def test_nobody_is_asked_without_an_address_with_maps_off_or_in_privacy_mode(config, asked):
    off = config.model_copy(deep=True)
    off.network.map_tiles = False

    for settings in (Config(), off, facts.asking_nobody(config)):
        assert not facts.surfaces_along(WAY, SportFamily.RIDE, settings).worth_telling()
    assert asked == []
    assert facts.surfaces_along(WAY, SportFamily.RIDE, config).worth_telling()
    assert len(asked) == 1
    assert config.network.overpass_url and config.network.map_tiles
