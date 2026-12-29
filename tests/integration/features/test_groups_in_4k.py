"""A 4K film made without a graphics chip: too much for groups, and whole without them."""

from __future__ import annotations

import subprocess

import pytest
import yaml

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap, UserHome
from tests.integration.features.film_slice import COLOURS, make_film, slice_library
from tests.integration.features.group_films import (
    _PROCESSOR_ONLY,
    _assert_photos_play,
    _film_with,
    _length,
    _only,
)

# WHY: a server with a graphics card answers for the models while this machine's processor draws
# the film. That is how `tier: auto` makes a 4K film without a graphics chip: Basic stops at 1080p.
_MODELS_ELSEWHERE = """
import immich_memories.config.tiers as _tiers

_tiers.inference_acceleration = lambda _inference: (True, "a service with a graphics card answers")
# None of its models run here, so its pictures are prepared and read as Basic's are.
_tiers.TIERS["gpu"] = _tiers.TIERS["basic"]
"""

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


def _automatic(home: UserHome) -> None:
    home.write_config(yaml.safe_load(home.config_path.read_text()) | {"tier": "auto"})


@pytest.mark.feature("photos.groups")
def test_a_4k_film_without_a_graphics_chip_shows_the_photos_of_its_groups_as_shots(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """In full HD the same film has its groups (`test_groups_on_any_machine.py`)."""
    with slice_library(tmp_path, fake_immich) as server:
        made = make_film(
            tmp_path, server, *_film_with("wall"), "--orientation", "portrait",
            "--resolution", "4k",
            effects=_only("wall") + _MODELS_ELSEWHERE, prepare=_automatic,
            env=outbound_trap.env() | _PROCESSOR_ONLY,
        )  # fmt: skip

    asked = [
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "csv=p=0",
    ]
    size = subprocess.run(["ffprobe", *asked, made.film], capture_output=True, text=True).stdout
    assert size.strip() == "2160,3840"
    # Not planned, rather than lost at the render: no shot is longer or shorter for a group.
    assert not [unit for unit in made.plan.units if unit.kind == "group"]
    assert not made.plan.lengths
    assert not list(made.drawings.glob("*.mp4"))
    # The minute that was asked, with every photo of the cut in it.
    assert _length(made) == pytest.approx(60, rel=0.05)
    _assert_photos_play(made, {row["asset_id"] for row in made.cut["carriers"]} & COLOURS.keys())
