"""What this install is allowed to contact outside the network it runs on, and whether the
scheduled job may still reach the local one."""

from pathlib import Path
from urllib.parse import urlsplit

from immich_memories.config import Config
from immich_memories.config.models.network import (
    EVENT_SEARCH_HOST,
    GEOCODING_HOST,
    GROUND_HEIGHTS_HOST,
    GROUND_LAND_HOSTS,
    MAP_TILE_HOST,
)
from immich_memories.preflight import CheckResult, CheckStatus

_OUTSIDE_CALLS = (
    ("geocoding", GEOCODING_HOST, "district, trip and place names in the film's language"),
    ("map_tiles", MAP_TILE_HOST, "the trip fly-over, the static map and the moves between places"),
    ("event_search", EVENT_SEARCH_HOST, "a race's or festival's name, and the pages it finds"),
    (
        "map_tiles",
        ", ".join((GROUND_HEIGHTS_HOST, *GROUND_LAND_HOSTS)),
        "the hills, woods and waters under a film's maps",
    ),
)


def outside_call_checks(config: Config) -> list[CheckResult]:
    """One row per third-party host this config allows, and nothing when none is on.

    A default install produces no rows at all: the absence is the statement. A self-hosted
    Nominatim is named in place of the public one, since that is the host the run reaches.
    """
    hosts = {"geocoding": config.network.geocoding_url.strip()}
    rows = [
        CheckResult(
            name=f"Outside call: {switch}",
            status=CheckStatus.WARNING,
            message=f"{hosts.get(switch) or host} will be contacted for {bought}",
            details=f"Set network.{switch}: {'off' if switch == 'event_search' else 'false'} to keep this run on your own network",
        )
        for switch, host, bought in _OUTSIDE_CALLS
        if getattr(config.network, switch) not in (False, "off")
    ]
    roads = config.network.overpass_url.strip()
    if not roads or not config.network.map_tiles:
        return rows
    rows.append(
        CheckResult(
            name="Outside call: overpass_url",
            status=CheckStatus.WARNING,
            message=f"{roads} will be contacted for the surface of the roads on a route",
            details="Empty network.overpass_url to keep this run on your own network",
        )
    )
    if fallback := config.network.overpass_fallback_url.strip():
        rows.append(
            CheckResult(
                name="Outside call: overpass_fallback_url",
                status=CheckStatus.WARNING,
                message=f"{urlsplit(fallback).hostname} will be contacted if the first map server fails",
                details="Empty network.overpass_fallback_url to ask only the first map server",
            )
        )
    return rows


def scheduled_local_network_rows(
    state_dir: Path | None = None, *, current: str | None = None
) -> list[CheckResult]:
    """A warning when the scheduled job's Python is not the one macOS allowed, else nothing.

    `preflight` closes every upgrade, and a native upgrade onto a new Python moves the
    interpreter macOS granted the Local Network permission to. The row stays until
    `auto install` checks the new one; only macOS records a check, so elsewhere it never shows.
    """
    from immich_memories.automation.local_network_check import interpreter_note
    from immich_memories.config.loader import config_state_dir

    note = interpreter_note(state_dir or config_state_dir(), current=current)
    if note is None:
        return []
    return [
        CheckResult(name="Scheduled runs: Local Network", status=CheckStatus.WARNING, message=note)
    ]
