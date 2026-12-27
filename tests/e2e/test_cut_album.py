"""Make an album on the run page: the cut's pictures become an Immich album, once (#3011);
with Photos only, the clip goes in as one still stacked under it (#3022)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from playwright.sync_api import Page, expect

from immich_memories.analysis.sources.snapshot import SNAPSHOT_NAME, source_payload
from immich_memories.api.models import Asset
from immich_memories.operations.run_index import record_run_attempt
from immich_memories.operations.storyboard import PLAN_FILE
from immich_memories.tracking import RunDatabase
from immich_memories.tracking.models import RunMetadata
from tests.e2e.fake_immich import FakeImmichServer, _asset_payload
from tests.e2e.fake_library import LIBRARY

pytestmark = pytest.mark.e2e

_BY_ID = {picture.asset_id: picture for picture in LIBRARY}
_STILLS = ("home-0702-kit-stuffie", "north-0712-0012", "trip-0712-bike-harbour")
_CLIP = "north-clip-0712-0"


def _seed(workspace, run_id: str, memory_type: str = "monthly_highlights") -> None:
    """A saved cut of three stills and a clip, never rendered."""
    RunDatabase(workspace.store()).save_run(
        RunMetadata(
            run_id=run_id,
            created_at=datetime.now(UTC),
            status="completed",
            memory_type=memory_type,
        )
    )
    attempt = workspace.cache_dir / "editorial-runs" / run_id / "attempts" / "a1"
    attempt.mkdir(parents=True)
    assets = {
        asset_id: Asset.model_validate(_asset_payload(_BY_ID[asset_id]))
        for asset_id in (*_STILLS, _CLIP)
    }
    carriers = [
        {
            "asset_id": asset_id,
            "taken": asset.local_taken_at.isoformat(),
            "story_episode": "july",
            "kind": "video" if asset_id == _CLIP else "photo",
            "seconds": 3.0,
            "why": "July: a day",
        }
        for asset_id, asset in assets.items()
    ]
    plan = {"story": {"thesis": "July.", "episodes": [{"episode": "july", "title": "July"}]}}
    (attempt / PLAN_FILE).write_text(json.dumps({**plan, "carriers": carriers}))
    (attempt / SNAPSHOT_NAME).write_text(
        json.dumps(source_payload(list(assets.values())), default=str)
    )
    record_run_attempt(run_id, attempt, attempt / "film.mp4", store=workspace.store())


def test_runs_names_the_album_of_a_film_filmed_as_a_trip(
    page: Page, launch_app_url: str, launch_workspace
) -> None:
    from immich_memories.processing.render_inputs import write_cut_titles

    run = "20250730_album_trip"
    _seed(launch_workspace, run, memory_type="trip")
    write_cut_titles(
        launch_workspace.cache_dir / "editorial-runs" / run / "attempts" / "a1",
        title=None,
        subtitle=None,
        source=None,
        preset_params={"album_id": "album-road-north", "album_name": "The road north"},
    )
    page.goto(f"{launch_app_url}/app/runs")
    card = page.locator(f'a[href="/app/runs/{run}"]')
    expect(card.get_by_text("Trip", exact=True)).to_be_visible()
    expect(card.get_by_text("The road north", exact=True)).to_be_visible()

    card.click()
    expect(page.get_by_role("heading", name="Trip", level=1)).to_be_visible()
    expect(page.get_by_text("The road north", exact=True)).to_be_visible()


@pytest.mark.feature("web.make-an-album")
def test_make_an_album_puts_the_cuts_photos_in_one_album_and_a_second_press_adds_nothing(
    page: Page, launch_app_url: str, launch_workspace, fake_immich_server: FakeImmichServer
) -> None:
    run = "20250731_cut_album"
    _seed(launch_workspace, run)
    before = set(fake_immich_server.made_albums)
    page.goto(f"{launch_app_url}/app/runs/{run}")
    panel = page.get_by_test_id("make-album")

    panel.get_by_label("Photos only").check()
    panel.get_by_role("button", name="Make an album").click()

    expect(panel.get_by_role("status")).to_contain_text("made: 4 new.")
    (made,) = set(fake_immich_server.made_albums) - before
    album = fake_immich_server.made_albums[made]
    (still,) = set(album["assets"]) - set(_STILLS)
    assert _CLIP not in album["assets"]
    assert fake_immich_server.uploads[int(still.removeprefix("uploaded-")) - 1].filename.endswith(
        "-still.jpg"
    )
    assert fake_immich_server.wire.requests.count(("POST", "/api/stacks")) == 1

    panel.get_by_role("button", name="Make an album").click()

    expect(panel.get_by_role("status")).to_contain_text("Added to album")
    expect(panel.get_by_role("status")).to_contain_text("0 new.")
    assert set(fake_immich_server.made_albums) - before == {made}
    # The second press reused the still: no second upload, no second stack.
    assert fake_immich_server.wire.requests.count(("POST", "/api/stacks")) == 1
    assert sorted(fake_immich_server.made_albums[made]["assets"]) == sorted((*_STILLS, still))
    page.reload()
    expect(page.get_by_role("link", name="Open the album in Immich")).to_have_attribute(
        "href", f"{fake_immich_server.base_url}/albums/{made}"
    )
