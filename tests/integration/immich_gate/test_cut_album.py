"""Real-Immich gate: a saved cut becomes an Immich album, once, and an album of the same name
is never touched (#3011)."""

from __future__ import annotations

import re

import pytest

from immich_memories.tracking import RunDatabase
from tests.integration.immich_fixtures import requires_immich
from tests.integration.immich_gate.gate_cli import run_cli

pytestmark = [requires_immich]

_KEPT = re.compile(r"Kept the cut as run (\d{8}_\d{6}_[0-9a-f]{4})")


def _album(gate_client, album_id: str) -> dict:
    return next(a for a in gate_client.get_albums() if a.get("id") == album_id)


def _asset_types(gate_client, album_id: str) -> dict[str, str]:
    return {a["id"]: a["type"] for a in gate_client.list_album_assets(album_id)}


@pytest.mark.feature("generate.create-album")
@pytest.mark.feature("runs.album")
@pytest.mark.feature("runs.album-photos-only")
def test_a_cut_becomes_one_album_and_making_it_again_adds_only_what_is_new(gate_client, gate_store):
    made = run_cli(
        "generate",
        "--memory-type",
        "monthly_highlights",
        "--year",
        "2025",
        "--month",
        "7",
        "--include-photos",
        "--no-music",
        "--no-render",
        "--create-album",
        "--photos-only",
    )
    output = made.stdout + made.stderr
    assert made.returncode == 0, output[-4000:]
    kept = _KEPT.findall(output)
    assert kept, output[-4000:]
    run_id = kept[0]
    album_id = RunDatabase(gate_store).get_run(run_id).immich_album_id
    assert album_id, output[-4000:]
    photos = _asset_types(gate_client, album_id)
    assert photos, output[-4000:]
    assert set(photos.values()) == {"IMAGE"}
    # Somebody's own album under the same name: never joined, never filled.
    name = _album(gate_client, album_id)["albumName"]
    theirs = gate_client.create_album(name)

    everything = run_cli("runs", "album", run_id)
    again = run_cli("runs", "album", run_id)

    assert everything.returncode == 0, (everything.stdout + everything.stderr)[-4000:]
    assert "Added to the album" in everything.stdout, everything.stdout
    assert again.returncode == 0, (again.stdout + again.stderr)[-4000:]
    assert "0 new items" in again.stdout, again.stdout
    assert RunDatabase(gate_store).get_run(run_id).immich_album_id == album_id
    held = _asset_types(gate_client, album_id)
    assert set(photos) <= set(held)
    assert gate_client.list_album_assets(theirs) == []
    assert RunDatabase(gate_store).get_run(run_id).output_path is None
