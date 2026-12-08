"""Real-Immich gate: a saved cut becomes an Immich album, once, and an album of the same name
is never touched (#3011). A photos-only album keeps each video as a still stacked under it,
uploaded once (#3022)."""

from __future__ import annotations

import json
import re
from collections.abc import Generator

import httpx
import pytest

from immich_memories.operations.album_stills import STILLS_FILE, video_shots
from immich_memories.operations.run_index import attempt_dir_for_run
from immich_memories.tracking import RunDatabase
from tests.integration.immich_fixtures import requires_immich
from tests.integration.immich_gate.gate_cli import run_cli

pytestmark = [requires_immich]

_KEPT = re.compile(r"Kept the cut as run (\d{8}_\d{6}_[0-9a-f]{4})")


def _album(gate_client, album_id: str) -> dict:
    return next(a for a in gate_client.get_albums() if a.get("id") == album_id)


def _asset_types(gate_client, album_id: str) -> dict[str, str]:
    return {a["id"]: a["type"] for a in gate_client.list_album_assets(album_id)}


@pytest.fixture
def made_stills(gate_config) -> Generator[list[str]]:
    """The stills a test made, deleted after it: they sit in the fixture month every other
    gate test counts."""
    made: list[str] = []
    yield made
    if made:
        httpx.request(
            "DELETE",
            f"{gate_config.immich.url.rstrip('/')}/api/assets",
            headers={"x-api-key": gate_config.immich.api_key},
            json={"ids": made, "force": True},
            timeout=30,
        ).raise_for_status()


def _stills_of(gate_store, run_id: str) -> dict[str, str]:
    """Each of the run's videos and the still it keeps for a photos-only album."""
    attempt = attempt_dir_for_run(run_id, store=gate_store)
    kept = json.loads((attempt / STILLS_FILE).read_text()).get(run_id, {})
    return {video: entry["still"] for video, entry in kept.items()}


def _video_stacks(gate_client, videos: set[str]) -> dict[str, set[str]]:
    """Each video's stack, by the video on top, as the set of what it holds."""
    return {
        stack.primary_asset_id: {member.id for member in stack.assets}
        for stack in gate_client.get_stacks()
        if stack.primary_asset_id in videos
    }


@pytest.mark.feature("generate.create-album")
@pytest.mark.feature("runs.album")
@pytest.mark.feature("runs.album-photos-only")
def test_a_cut_becomes_one_album_and_making_it_again_adds_only_what_is_new(
    gate_client, gate_store, made_stills
):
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
    stills = _stills_of(gate_store, run_id)
    made_stills.extend(stills.values())
    assert set(stills.values()) <= set(photos)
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
    # The default album takes each video as itself.
    assert set(stills) <= {asset_id for asset_id, kind in held.items() if kind == "VIDEO"}
    assert gate_client.list_album_assets(theirs) == []
    assert RunDatabase(gate_store).get_run(run_id).output_path is None


@pytest.mark.feature("runs.album-photos-only")
def test_a_photos_only_album_keeps_each_video_as_one_still_stacked_under_it(
    gate_client, gate_store, made_stills
):
    # The fixture month's clips alone: a cut of videos, the case a photo frame loses.
    made = run_cli(
        "generate",
        "--memory-type",
        "monthly_highlights",
        "--year",
        "2025",
        "--month",
        "7",
        "--no-photos",
        "--no-music",
        "--no-render",
        "--create-album",
        "--photos-only",
    )
    output = made.stdout + made.stderr
    assert made.returncode == 0, output[-4000:]
    run_id = _KEPT.findall(output)[0]
    album_id = RunDatabase(gate_store).get_run(run_id).immich_album_id
    videos = {
        shot.video_id for shot in video_shots(attempt_dir_for_run(run_id, store=gate_store), None)
    }
    assert videos, output[-4000:]

    stills = _stills_of(gate_store, run_id)
    made_stills.extend(stills.values())
    held = _asset_types(gate_client, album_id)
    stacks = _video_stacks(gate_client, videos)
    assert set(stills) == videos
    assert len(set(stills.values())) == len(videos)
    assert set(held.values()) == {"IMAGE"}
    assert set(held) == set(stills.values())
    # Each still sits in its own video's stack, the video on top.
    assert all(still in stacks[video] for video, still in stills.items())

    again = run_cli("runs", "album", run_id, "--photos-only")
    assert again.returncode == 0, (again.stdout + again.stderr)[-4000:]
    assert "0 new items" in again.stdout, again.stdout
    assert "kept from before" in again.stdout, again.stdout
    assert _asset_types(gate_client, album_id) == held
    assert _stills_of(gate_store, run_id) == stills
    assert _video_stacks(gate_client, videos) == stacks

    # The default album takes each video as itself, next to its still.
    everything = run_cli("runs", "album", run_id)
    assert everything.returncode == 0, (everything.stdout + everything.stderr)[-4000:]
    full = _asset_types(gate_client, album_id)
    assert videos <= {asset_id for asset_id, kind in full.items() if kind == "VIDEO"}
