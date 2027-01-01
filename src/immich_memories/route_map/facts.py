"""What outside sources know about a way, and the time a film's length leaves to tell it.

They are asked only while the settings allow it, for the first step of a run that needs it. The
answer is kept, so the steps after it ask nobody.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.route_map.names import GROUND_FOLDER
from immich_memories.route_map.roads import MapServer, roads_around
from immich_memories.route_map.stretches import Surfaces
from immich_memories.route_map.town import Town, town_around
from immich_memories.tracks.line import Line
from immich_memories.tracks.rules import SportFamily

if TYPE_CHECKING:
    from immich_memories.config.loader import Config

__all__ = ["asking_nobody", "ground_folder", "map_server", "surfaces_along", "town_of"]


def ground_folder(config: Config) -> Path:
    return config.cache.cache_path / GROUND_FOLDER


def surfaces_along(lines: Sequence[Line], sport: SportFamily, config: Config) -> Surfaces:
    """The surfaces a way was on, none where nobody may be asked or nobody knows."""
    address = map_server(config)
    roads = roads_around(address, Line.joined(lines), ground_folder(config)) if address else []
    return Surfaces.under(lines, sport, roads)


def town_of(lines: Sequence[Line], config: Config) -> Town:
    """The streets around a way, none where nobody may be asked or nobody knows."""
    return town_around(map_server(config), Line.joined(lines), ground_folder(config))


def map_server(config: Config) -> str:
    network = config.network
    if not network.map_tiles or not network.overpass_url.strip():
        return ""
    return MapServer(network.overpass_url.strip(), network.overpass_fallback_url.strip())


def asking_nobody(config: Config, *, privacy_mode: bool = True) -> Config:
    """The same settings without a server to ask about a route, which a film in privacy mode
    doesn't draw."""
    if not privacy_mode:
        return config
    network = config.network.model_copy(update={"overpass_url": "", "overpass_fallback_url": ""})
    return config.model_copy(update={"network": network})
