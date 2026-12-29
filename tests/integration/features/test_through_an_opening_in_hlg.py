"""A HLG film goes through the arch in the photos' own colours, and evenly in the middle."""

from __future__ import annotations

import pytest

from tests.features.cli_harness import OutboundTrap
from tests.integration.features.hdr_films import HLG
from tests.integration.features.opening_films import (
    ARCH,
    NIGHT,
    assert_the_photos_keep_their_own_colours,
    assert_the_view_changes_over_as_in_an_ordinary_film,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("render.found-joins"),
]


@pytest.mark.parametrize("month_with_arch", [(ARCH, HLG)], ids=["hlg"], indirect=True)
def test_an_hdr_film_goes_through_the_arch_in_the_photos_own_colours(
    tmp_path, month_with_arch, outbound_trap: OutboundTrap
):
    assert_the_photos_keep_their_own_colours(tmp_path, month_with_arch, HLG, outbound_trap)


@pytest.mark.parametrize("month_with_arch", [(ARCH, HLG, NIGHT)], ids=["hlg"], indirect=True)
def test_the_view_changes_over_in_an_hdr_film_as_in_an_ordinary_one(
    tmp_path, month_with_arch, outbound_trap: OutboundTrap
):
    assert_the_view_changes_over_as_in_an_ordinary_film(
        tmp_path, month_with_arch, HLG, outbound_trap
    )
