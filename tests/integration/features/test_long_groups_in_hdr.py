"""Groups that need a long film, in a finished PQ film and a finished HLG one."""

from __future__ import annotations

import pytest

from immich_memories import generate_dynamic
from tests.integration.features.group_films import _IN_LONG_FILMS, Film
from tests.integration.features.hdr_effects import assert_shows_each_picture_as_it_is_on_its_own
from tests.integration.features.hdr_films import HLG, PQ

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize("transfer", [PQ, HLG], ids=["pq", "hlg"])
@pytest.mark.parametrize("effect", sorted(generate_dynamic._DRAWERS.keys() & _IN_LONG_FILMS))
def test_a_group_shows_each_picture_as_it_is_on_its_own(hdr_film: Film, effect: str, transfer: str):
    assert_shows_each_picture_as_it_is_on_its_own(hdr_film, effect, transfer)
