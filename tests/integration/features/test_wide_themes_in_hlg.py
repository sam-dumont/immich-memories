"""A themed moment in a finished wide HLG film: its HDR marks, and the pictures of its group in their
colours."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.group_films import Film
from tests.integration.features.hdr_films import HLG
from tests.integration.features.themes_in_hdr import (
    assert_a_themed_moment_shows_each_picture,
    themed_films,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.fixture(scope="module")
def film(
    tmp_path_factory: pytest.TempPathFactory,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> Iterator[Film]:
    with themed_films(tmp_path_factory, fake_immich, outbound_trap) as films:
        yield films


@pytest.mark.feature("photos.themes")
def test_a_themed_moment_shows_each_picture_as_it_is_on_its_own(film: Film):
    assert_a_themed_moment_shows_each_picture(film, HLG, "landscape")
