"""A library with overviews gives the film the same library gives without them (#3470).

Overviews made by an earlier version also hold the pictures its text model would throw out,
judged from captions alone. They stay in the store, and no film may read them.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import OutboundTrap, UserHome
from tests.integration.features.real_editor import cut_of, home_on

pytestmark = pytest.mark.fake_immich_only("reads the plan's shots")

_MONTH = ("--start", "2025-07-01", "--end", "2025-07-31", "--include-photos", "--quiet")
_MONTH += ("--no-music",)


def _episodes_read(plan: dict) -> list[dict]:
    """The scenes the film was drafted from, under the names a reading of them is kept."""
    for record in sorted(Path(plan["__attempt_dir__"]).rglob("*.json")):
        found = json.loads(record.read_text())
        lineage = found.get("lineage") if isinstance(found, dict) else None
        if lineage and lineage.get("episode_readings"):
            return lineage["episode_readings"]
    raise AssertionError("the plan names no scene")


def _keep_old_overviews(home: UserHome, episodes: list[dict], rejected: list[str]) -> None:
    """What an earlier version left behind: each scene read, these pictures thrown out."""
    rejects = json.dumps([{"asset_id": asset, "bucket": "alike"} for asset in rejected])
    now = datetime.now(UTC).replace(tzinfo=None).isoformat(" ")
    with sqlite3.connect(home.root / ".immich-memories" / "store.db") as store:
        store.executemany(
            "INSERT INTO editorial_episode_readings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (e["group_id"], "an-earlier-text-model", e["evidence_key"], json.dumps(rejected),
                 "A summer day.", "[]", rejects, "[]", now)
                for e in episodes
            ],
        )  # fmt: skip


@pytest.mark.feature("selection.same-film-with-overviews")
def test_old_rejects_change_no_picture_of_the_film(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    unprepared = cut_of(home_on(tmp_path / "bare", fake_immich, outbound_trap.env()), *_MONTH)
    chosen = [row["asset_id"] for row in unprepared["carriers"]]
    plain = [row["asset_id"] for row in unprepared["carriers"] if not row.get("favourite")]
    assert len(plain) >= 3, "a star was never thrown out, so the film needs other pictures"

    prepared = home_on(tmp_path / "prepared", fake_immich, outbound_trap.env())
    assert prepared.run("runs", "list").returncode == 0
    _keep_old_overviews(prepared, _episodes_read(unprepared), plain)

    assert [row["asset_id"] for row in cut_of(prepared, *_MONTH)["carriers"]] == chosen
