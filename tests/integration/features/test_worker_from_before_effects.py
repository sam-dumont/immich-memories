"""`generate` with a render worker from before effects: the plain film, and one line that says so."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import slice_library
from tests.integration.features.group_films import _FILM
from tests.integration.features.worker_films import (
    made_with_a_worker,
    with_uuids,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_UPRIGHT = (*_FILM, "--orientation", "portrait")
_DRAWS_NONE = "draws no effects"

# A worker from before effects says nothing of them.
_FROM_BEFORE = """
from immich_memories_render_worker.native import NativeRenderer as _Renderer

_health = _Renderer.health
_Renderer.health = lambda self: {
    key: value for key, value in _health(self).items() if not key.startswith("effects")
}
"""


@pytest.mark.feature("render.worker-effects")
def test_a_worker_from_before_effects_still_makes_a_new_film(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """Its pairs play a few seconds past their shots, which the film's length has room for."""
    with slice_library(tmp_path / "library", fake_immich) as named, with_uuids(named) as server:
        said, film = made_with_a_worker(
            tmp_path / "there", server, *_UPRIGHT, before=_FROM_BEFORE, env=outbound_trap.env()
        )

    assert film.stat().st_size
    assert said.output.count(_DRAWS_NONE) == 1, said.explain()
