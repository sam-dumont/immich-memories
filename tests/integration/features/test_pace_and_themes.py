"""A lively film with themed moments keeps them and its groups. In HDR: `test_pace_in_pq.py`, `_hlg`."""

from __future__ import annotations

import pytest

from tests.integration.features.pace_films import _keeps_its_groups, _plays

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.pace"),
]


def test_a_lively_film_with_themed_moments_keeps_them_and_its_groups(themed_film):
    calm, lively = themed_film("calm"), themed_film("lively")

    assert calm.plan.passages
    assert len(lively.plan.passages) >= len(calm.plan.passages)
    _keeps_its_groups(calm, lively)
    assert _plays(lively)
