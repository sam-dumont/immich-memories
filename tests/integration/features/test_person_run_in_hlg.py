"""One person through time in a finished HLG film: 10 bits, and everybody in their own colour."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.hdr_films import HLG
from tests.integration.features.person_run_in_hdr import (
    assert_everybody_has_their_own_colour,
    library_in,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.one-person"),
]


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    with library_in(HLG, tmp_path_factory.mktemp("library"), fake_immich) as server:
        yield server


def test_everybody_has_the_colour_the_film_shows_them_in_on_their_own(
    tmp_path, library, outbound_trap: OutboundTrap
):
    assert_everybody_has_their_own_colour(tmp_path, library, outbound_trap, HLG)
