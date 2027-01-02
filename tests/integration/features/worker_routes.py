"""The film the tests of a render worker's route map make twice: by the app, and by a worker."""

from __future__ import annotations

from pathlib import Path

from immich_memories.route_map.names import ROUTE_ABOVE
from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film, slice_library
from tests.integration.features.hdr_films import HDR_OUTPUT
from tests.integration.features.recordings import (
    CAPTIONED,
    GROUND_FROM_HERE,
    race_files,
)
from tests.integration.features.route_films import _DAY, ONLY_A_MAP, recorded_by_the_owner
from tests.integration.features.route_maps_in_hdr import _originals, _pictures
from tests.integration.features.worker_films import (
    KNOWS_UUIDS,
    assert_same_picture,
    by_a_worker,
    with_uuids,
)

__all__ = ["assert_route_alike"]

# The captions of the race, by the ids this library has.
_BY_UUID = """
from tests.integration.features.worker_films import in_uuids as _in_uuids

_said |= {_in_uuids(key): caption for key, caption in _said.items()}
"""


def assert_route_alike(
    tmp_path: Path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
    transfer: str,
) -> None:
    """The track files stay with the app: the worker has the line of this day, for this film."""
    pictures = _pictures(transfer)
    originals = _originals(tmp_path, pictures, transfer)
    tiles = outbound_trap.env() | {"IMMICH_MEMORIES_NETWORK__MAP_TILES": "true"}
    with (
        slice_library(tmp_path / "library", fake_immich, more=pictures) as named,
        named.serving(originals),
        with_uuids(named) as server,
    ):
        made = make_film(
            tmp_path / "film", server, *_DAY,
            effects=CAPTIONED + _BY_UUID + KNOWS_UUIDS + GROUND_FROM_HERE + ONLY_A_MAP,
            env=tiles | HDR_OUTPUT | {
                "IMMICH_MEMORIES_EFFECTS__LEVEL": "heavy",
                "IMMICH_MEMORIES_HARDWARE__ENABLED": "false",
            },
            prepare=recorded_by_the_owner(race_files(sensors=True)),
        )  # fmt: skip
        there = by_a_worker(made, before=GROUND_FROM_HERE, env=tiles)

    assert ROUTE_ABOVE in {unit.effect for unit in made.plan.units}
    assert_same_picture(made.film, there, transfer)
    # Neither the file nor a place of it is in what the worker wrote down.
    log = (made.home.root.with_name("worker") / "worker.log").read_text()
    assert "race.gpx" not in log
    assert '"powers":' not in log and '"hearts":' not in log
    places = {f"{p.place.latitude:.3f}" for p in pictures if p.place}
    assert places and not [place for place in places if place in log]
