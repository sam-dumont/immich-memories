"""What the groups of a real film could be made of, on the fixture library.

No effect of this version asks for extra pictures, so the child gets one that asks and shows
nothing. Discovery, preparation, the editor and the search are production code; the model
producers are the scripted ones of `scripted_preparation.py`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import LIBRARY
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.real_editor import home_on, library_with_held, run
from tests.integration.features.scripted_preparation import _SCRIPTED_PREPARATION

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_WITH_A_MAKER = """
from immich_memories.analysis.dynamic import step


class Asks:
    switch = None
    extra_pictures = ()

    def units(self, cut):
        return ()


# WHY: no maker of this version shows extra pictures, and without one nothing looks for them.
step._MAKERS = (lambda _film: Asks(),)
"""


def test_a_real_film_has_photos_that_may_move_and_extra_pictures_beside_them(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    with library_with_held(tmp_path / "immich", fake_immich) as server:
        home = home_on(tmp_path / "home", server, outbound_trap.env())
        result = run(
            home, "generate", "--memory-type", "year_in_review", "--year",
            LIBRARY[0].taken_at[:4], "--duration", "60", "--include-photos", "--no-music",
            "--quiet", "--no-render", child=_WITH_A_MAKER + _SCRIPTED_PREPARATION,
        )  # fmt: skip
    assert result.returncode == 0, result.explain()

    [kept] = home.root.glob(".immich-memories/**/dynamic-plan.private.json")
    plan = json.loads((kept.parent / "plan.private.json").read_text())
    shots = {row["asset_id"]: row for row in plan["carriers"]}
    # Selection names a screen on every row; a shot alone on its own has a list of one.
    assert all(row["slot"] for row in shots.values())
    alone = {
        key
        for key, row in shots.items()
        if row["slot"] == [key] and row["kind"] in {"still", "live-still"}
    }
    found = plan["group_material"]
    assert alone
    assert {photo["asset_id"] for photo in found["photos"]} == alone
    extras = {extra["asset_id"] for extra in found["extras"]}
    assert extras
    assert not extras & shots.keys()
