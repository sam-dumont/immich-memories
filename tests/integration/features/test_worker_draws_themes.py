"""Themed moments from a render worker: frame by frame the film made without a worker."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film
from tests.integration.features.hdr_films import HDR_OUTPUT, PQ
from tests.integration.features.hdr_films import hdr_library as library_of
from tests.integration.features.theme_films import (
    _CAPTIONS,
    _DESCRIBED,
    _MONTH,
    _library_says,
)
from tests.integration.features.worker_films import (
    KNOWS_UUIDS,
    assert_same_picture,
    by_a_worker,
    in_uuids,
    with_uuids,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.fixture
def root(tmp_path: Path) -> Iterator[Path]:
    yield tmp_path / "film"


@pytest.mark.feature("render.worker-effects")
def test_a_worker_draws_themed_moments(
    tmp_path: Path, root: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    says = _library_says(outbound_trap, json.loads(in_uuids(json.dumps(_CAPTIONS))))
    with library_of(tmp_path / "library", fake_immich) as named, with_uuids(named) as server:
        made = make_film(
            root, server, *_MONTH,
            effects=KNOWS_UUIDS + _DESCRIBED, env=says | HDR_OUTPUT,
        )  # fmt: skip
        there = by_a_worker(made)

    assert made.plan.passages
    assert_same_picture(made.film, there, PQ)
