"""The end of a year of faces in a finished HLG film. A file of its own: each of these films takes a
CI machine over ten minutes, and the tests of one file wait for each other."""

from __future__ import annotations

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.face_run_in_hdr import (
    assert_the_last_face_opens_as_in_a_standard_film,
    library_in,
)
from tests.integration.features.hdr_films import HLG

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.face-run"),
]


def test_the_last_face_opens_onto_its_photo_as_light_as_in_a_standard_film(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    with library_in(HLG, tmp_path / "library", fake_immich, last_is_plain=True) as library:
        assert_the_last_face_opens_as_in_a_standard_film(tmp_path, library, outbound_trap, HLG)
