"""The film the tests of a render worker's groups make twice: by the app, and by a worker."""

from __future__ import annotations

from pathlib import Path

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import click_track, make_film, slice_library
from tests.integration.features.group_films import _FILM
from tests.integration.features.hdr_films import HDR_OUTPUT, HLG, STANDARD, hdr_library
from tests.integration.features.worker_films import (
    KNOWS_UUIDS,
    assert_same_picture,
    by_a_worker,
    with_uuids,
)

__all__ = ["assert_groups_alike"]


def assert_groups_alike(
    tmp_path: Path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
    transfer: str,
    orientation: str,
) -> None:
    """A year's film with groups and joins is, frame by frame, the one a worker makes of it."""
    library = slice_library if transfer == STANDARD else hdr_library
    more = {"with_video": True} if transfer == HLG else {}
    output = {} if transfer == STANDARD else HDR_OUTPUT
    # In a square film of a minute the one group that fits the photos has no time.
    longer = ("--duration", "75") if orientation == "square" else ()
    # With a song, whose beat moves the cuts and the pictures that come in.
    click_track(tmp_path / "click.wav", 100, seconds=120.0)
    with library(tmp_path / "library", fake_immich, **more) as named, with_uuids(named) as server:
        made = make_film(
            tmp_path / "film", server, *_FILM, *longer, "--orientation", orientation,
            effects=KNOWS_UUIDS, env=outbound_trap.env() | output, music=tmp_path / "click.wav",
        )  # fmt: skip
        there = by_a_worker(made)

    assert {"group", "join"} <= {unit.kind for unit in made.plan.units}
    assert_same_picture(made.film, there, transfer)
