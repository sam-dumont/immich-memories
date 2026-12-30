"""`generate` with a render worker, from the choice of pictures to the finished film: the film this
app makes on its own."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film, slice_library
from tests.integration.features.group_films import _FILM
from tests.integration.features.hdr_films import STANDARD
from tests.integration.features.worker_films import (
    KNOWS_UUIDS,
    assert_same_picture,
    made_with_a_worker,
    with_uuids,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_UPRIGHT = (*_FILM, "--orientation", "portrait")
_DRAWS_NONE = "draws no effects"


@pytest.mark.feature("render.worker-effects")
def test_a_new_film_from_a_worker_is_the_one_made_without_it(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    with slice_library(tmp_path / "library", fake_immich) as named, with_uuids(named) as server:
        made = make_film(
            tmp_path / "here", server, *_UPRIGHT, effects=KNOWS_UUIDS, env=outbound_trap.env()
        )
        said, there = made_with_a_worker(
            tmp_path / "there", server, *_UPRIGHT, env=outbound_trap.env()
        )

    assert {"group", "join"} <= {unit.kind for unit in made.plan.units}
    assert _DRAWS_NONE not in said.output
    assert_same_picture(made.film, there, STANDARD)
