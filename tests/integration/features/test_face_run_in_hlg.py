"""A year of faces in a finished HLG film: lighter than white stays lighter than white."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.face_run_in_hdr import (
    assert_a_bright_window_keeps_its_light_and_its_colour,
    assert_the_last_face_opens_as_in_a_standard_film,
    library_in,
)
from tests.integration.features.hdr_films import HLG

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.face-run"),
]


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    with library_in(HLG, tmp_path_factory.mktemp("library"), fake_immich) as server:
        yield server


def test_a_bright_window_behind_the_face_keeps_its_light_and_its_colour(
    tmp_path, library, outbound_trap: OutboundTrap
):
    assert_a_bright_window_keeps_its_light_and_its_colour(tmp_path, library, outbound_trap, HLG)


def test_the_last_face_opens_onto_its_photo_as_light_as_in_a_standard_film(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    with library_in(HLG, tmp_path / "library", fake_immich, last_is_plain=True) as library:
        assert_the_last_face_opens_as_in_a_standard_film(tmp_path, library, outbound_trap, HLG)
