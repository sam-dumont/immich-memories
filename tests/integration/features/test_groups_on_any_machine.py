"""Groups in films made without a graphics chip, with a model that gives no answer."""

from __future__ import annotations

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film, slice_library
from tests.integration.features.group_films import (
    _PROCESSOR_ONLY,
    _assert_plays,
    _film_with,
    _groups,
    _only,
)

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.mark.feature("photos.groups")
@pytest.mark.parametrize(
    ("kind", "orientation"),
    [
        ("wall", "portrait"),
        ("mosaic", "landscape"),
        ("cloud", "portrait"),
        ("carousel", "portrait"),
    ],
)
def test_a_film_has_groups_without_a_graphics_chip_or_a_model_that_answers(
    tmp_path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
    kind: str,
    orientation: str,
):
    """The small checks every install makes on its processor are enough to add pictures."""
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *_film_with(kind), "--orientation", orientation,
            effects=_only(kind), env=outbound_trap.env() | _PROCESSOR_ONLY,
        )  # fmt: skip

    assert "left out" not in made.result.output
    for unit in _groups(made):
        _assert_plays(made, unit)
