"""A wall that shows heads from near in a finished HLG film: every picture keeps its own colour."""

from __future__ import annotations

import pytest

from immich_memories.processing.group_grids import WALL
from tests.integration.features.group_films import Film
from tests.integration.features.hdr_effects import assert_shows_each_picture_as_it_is_on_its_own
from tests.integration.features.hdr_films import HLG

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
def test_a_wall_of_heads_shows_each_picture_as_it_is_on_its_own(hdr_film: Film):
    assert_shows_each_picture_as_it_is_on_its_own(hdr_film, WALL, HLG, near=True)
