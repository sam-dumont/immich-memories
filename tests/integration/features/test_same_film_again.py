"""The same period, library and settings give the same film, however often it is made."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import CARRIERS, LIVE_DAY, LIVE_PICTURES
from tests.features.cli_harness import OutboundTrap
from tests.integration.features import real_editor
from tests.integration.features.scripted_preparation import run_prepared

pytestmark = pytest.mark.fake_immich_only("swaps one of its videos")

_CLIP = next(p for p in CARRIERS if p.day == "2025-07-15")
_LIVE_PHOTO = next(p for p in LIVE_PICTURES if p.motion == "moving")


def _standing_still(video: Path, folder: Path) -> Path:
    """The video's first frame, for as long as a shot: a clip in which nothing moves."""
    still = folder / "frozen.mp4"
    hold = "trim=end_frame=1,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=8"
    command = ["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vf", hold, "-an"]
    subprocess.run([*command, "-c:v", "libx264", "-g", "25", str(still)], check=True)
    return still


def _made_three_times(
    home, where: Path, *period: str, **clip: str
) -> tuple[list[list[dict]], set[str]]:
    """The shots of the same film, made three times in a row in one library from the same draft,
    and what that draft had chosen."""
    films, drafts = [], []
    for _ in range(3):
        made = run_prepared(
            home, "generate", *period, "--no-render", "--quiet",
            heads={_CLIP.asset_id: {"activity": "performing", **clip}},
        )  # fmt: skip
        assert made.returncode == 0, made.explain()
        plans = where.rglob("attempts/*/plan.private.json")
        plan = max(plans, key=lambda p: p.parent.name)
        films.append(json.loads(plan.read_text())["carriers"])
        # A film can come out the same by luck; what earlier runs left behind shows in its draft.
        draft = plan.parent / "nas-draft" / plan.name
        drafts.append(_shots(json.loads(draft.read_text())["carriers"]))
    assert drafts[0] == drafts[1] == drafts[2]
    return films, {shot[0] for shot in drafts[0]}


def _shots(film: list[dict]) -> list[tuple]:
    return [(row["asset_id"], row["kind"], round(row["seconds"], 2)) for row in film]


@pytest.mark.feature("selection.same-film-again")
@pytest.mark.parametrize("frozen", [False, True], ids=["as shot", "one stands still"])
def test_a_film_made_again_has_the_same_shots(
    frozen, tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """What the first run measured of its own shots must not change the next run's first choice."""
    home = real_editor.home_on(tmp_path / "home", fake_immich, outbound_trap.env())
    served = {}
    if frozen:
        served[_CLIP.asset_id] = _standing_still(fake_immich.original(_CLIP.asset_id), tmp_path)

    month = ("--start", "2025-07-01", "--end", "2025-07-31", "--no-photos")
    with fake_immich.serving(served):
        films, draft = _made_three_times(home, tmp_path / "home", *month)

    first = _shots(films[0])
    assert first == _shots(films[1]) == _shots(films[2])
    assert len(first) >= 4
    shown = {row["asset_id"] for row in films[0]}
    assert _CLIP.asset_id in draft
    assert frozen is not (_CLIP.asset_id in shown)
    # Another picture has the place of the one that stands still, in the first film already.
    assert not frozen or shown - draft


@pytest.mark.feature("selection.same-film-again")
def test_a_video_whose_frames_miss_their_subject_changes_no_later_film(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """Its preview shows somebody; only the run that opened it knows what the rest shows."""
    home = real_editor.home_on(tmp_path / "home", fake_immich, outbound_trap.env())

    films, _ = _made_three_times(
        home, tmp_path / "home", "--start", "2025-07-01", "--end", "2025-07-31", "--no-photos",
        clip_frames="lone_everyday_object",
    )  # fmt: skip

    first = _shots(films[0])
    assert first == _shots(films[1]) == _shots(films[2])
    assert _CLIP.asset_id not in {row["asset_id"] for row in films[0]}


@pytest.mark.feature("selection.same-film-again")
def test_a_film_with_live_photos_made_again_has_the_same_shots(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """A Live Photo's clip is measured after it was chosen, and the store keeps the number."""
    home = real_editor.home_on(tmp_path / "home", fake_immich, outbound_trap.env())

    films, _ = _made_three_times(home, tmp_path / "home", "--start", LIVE_DAY, "--end", LIVE_DAY)

    first = _shots(films[0])
    assert first == _shots(films[1]) == _shots(films[2])
    assert "live-motion" in {row["kind"] for row in films[0]}


@pytest.mark.feature("selection.same-film-again")
def test_a_live_photo_that_stands_still_changes_no_later_film(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """Until its clip is measured it counts as moving, and the first film is drafted on that."""
    home = real_editor.home_on(tmp_path / "home", fake_immich, outbound_trap.env())
    clip = _LIVE_PHOTO.live_video_id
    served = {clip: _standing_still(fake_immich.original(clip), tmp_path)}

    with fake_immich.serving(served):
        films, _ = _made_three_times(
            home, tmp_path / "home", "--start", LIVE_DAY, "--end", "2025-07-13"
        )

    first = _shots(films[0])
    assert first == _shots(films[1]) == _shots(films[2])
    assert (_LIVE_PHOTO.asset_id, "live-still") in {row[:2] for row in first}
    # Drafted again with that known, the film would lose its only video and win no other.
    assert "video" in {row["kind"] for row in films[0]}
