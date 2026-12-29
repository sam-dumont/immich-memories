"""The groups of a lively HLG film with themed moments show each picture in its own colours."""

from __future__ import annotations

import pytest

from tests.integration.features.hdr_films import HLG
from tests.integration.features.pace_films import (
    assert_groups_of_a_lively_hdr_film_keep_their_colours,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.pace"),
]


def test_the_groups_of_a_lively_hlg_film_show_each_picture_in_its_colours(
    themed_film, monkeypatch: pytest.MonkeyPatch
):
    assert_groups_of_a_lively_hdr_film_keep_their_colours(themed_film, HLG, monkeypatch)
