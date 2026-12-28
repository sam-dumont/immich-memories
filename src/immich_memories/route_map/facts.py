"""What outside sources know about a way, and the time a film's length leaves to tell it.

They are asked only while the settings allow it, for the first step of a run that needs it. The
answer is kept, so the steps after it ask nobody.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from immich_memories.route_map.names import GROUND_FOLDER
from immich_memories.route_map.pace import MAP_SECONDS, SHORTEST_SECONDS
from immich_memories.route_map.roads import roads_around
from immich_memories.route_map.stretches import Surfaces
from immich_memories.route_map.town import Town, town_around
from immich_memories.tracks.line import Line
from immich_memories.tracks.rules import SportFamily

if TYPE_CHECKING:
    from immich_memories.config.loader import Config
    from immich_memories.tracks.film import Outing

__all__ = ["asking_nobody", "ground_folder", "map_lengths", "surfaces_along", "town_of"]


def ground_folder(config: Config) -> Path:
    return config.cache.cache_path / GROUND_FOLDER


def surfaces_along(lines: Sequence[Line], sport: SportFamily, config: Config) -> Surfaces:
    """The surfaces a way was on, none where nobody may be asked or nobody knows."""
    address = _server(config)
    roads = roads_around(address, Line.joined(lines), ground_folder(config)) if address else []
    return Surfaces.under(lines, sport, roads)


def town_of(lines: Sequence[Line], config: Config) -> Town:
    """The streets around a way, none where nobody may be asked or nobody knows."""
    return town_around(_server(config), Line.joined(lines), ground_folder(config))


def _server(config: Config) -> str:
    network = config.network
    return network.overpass_url.strip() if network.map_tiles else ""


def map_lengths(outing: Outing | None, config: Config) -> tuple[float, ...]:
    """The seconds of the maps an outing would like, in the order they matter: all of it first,
    then one for each thing worth telling on the way. None without an outing, or where nobody may
    be asked for the ground of a map."""
    if outing is None or not config.network.map_tiles:
        return ()
    facts = surfaces_along(outing.lines, outing.sport, config).worth_telling()
    return (MAP_SECONDS, *(SHORTEST_SECONDS for _ in facts))


def asking_nobody(config: Config, *, privacy_mode: bool = True) -> Config:
    """The same settings without a server to ask about a route, which a film in privacy mode
    doesn't draw."""
    if not privacy_mode:
        return config
    network = config.network.model_copy(update={"overpass_url": ""})
    return config.model_copy(update={"network": network})
