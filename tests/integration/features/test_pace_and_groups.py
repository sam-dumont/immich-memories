"""A lively film has shorter photos and keeps its walls and mosaics: they get their time first.

Whole films on the fixture library, all of whose shots look calm or all lively. Two minutes of it are
in `test_pace_in_a_long_film.py`, and themed moments and HDR in `test_pace_and_themes.py`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.pace_films import assert_keeps_the_groups_of_a_calm_one

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.pace"),
]


@pytest.mark.parametrize(("orientation", "seconds"), [("landscape", 60), ("portrait", 75)])
def test_a_lively_film_keeps_the_groups_of_a_calm_one(
    tmp_path: Path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
    orientation: str,
    seconds: int,
):
    assert_keeps_the_groups_of_a_calm_one(
        tmp_path, fake_immich, outbound_trap, orientation, seconds
    )
