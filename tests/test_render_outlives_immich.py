"""A film whose Immich restarts mid-render is whole; one whose Immich stays away says so."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import httpx
import pytest

from immich_memories.api.immich import ImmichAPIError
from immich_memories.api.models import AssetType
from immich_memories.api.sync_client import SyncImmichClient
from immich_memories.config.loader import Config
from immich_memories.db import open_store
from immich_memories.generate import GenerationError, GenerationParams, generate_memory
from immich_memories.generate_lost_shots import lost_shot_warnings, shots_lost_to_outage
from immich_memories.tracking.models import RunMetadata
from immich_memories.tracking.report_context import record_config
from immich_memories.tracking.run_database import RunDatabase
from immich_memories.tracking.run_observations import observe_run
from tests.conftest import make_clip
from tests.immich_outage import MINUTE, OutageClock, RestartingImmich, use

SHOTS = [f"00000000-0000-4000-8000-{n:012d}" for n in range(3)]
FOREVER = float("inf")


@pytest.fixture(scope="module")
def footage(tmp_path_factory) -> bytes:
    path = tmp_path_factory.mktemp("footage") / "source.mov"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=2",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path),
        ],
        check=True,
    )  # fmt: skip
    return path.read_bytes()


@pytest.fixture(autouse=True)
def _a_host_without_a_gpu(monkeypatch):
    # WHY: a CI runner has a /dev/dri it can't open, and the first film of a test process
    # warns about it. These tests read the run's warnings, whichever test ran before them.
    monkeypatch.setattr("immich_memories.processing.hardware._dri_present", lambda: False)


@pytest.fixture
def clock() -> OutageClock:
    return OutageClock()


def _params(tmp_path: Path, client: SyncImmichClient, **asked: object) -> GenerationParams:
    config = Config(
        immich={"url": client.base_url, "api_key": client.api_key},
        cache={"directory": str(tmp_path / "cache"), "database": str(tmp_path / "runs.db")},
        hardware={"enabled": False},
        title_screens={"enabled": False},
        analysis={"download_workers": 2, "source_prepare_workers": 2},
    )
    return GenerationParams(
        clips=[make_clip(shot, width=160, height=90, duration=2.0, codec="h264") for shot in SHOTS],
        output_path=tmp_path / "film.mp4",
        config=config,
        client=client,
        no_music=True,
        **asked,  # type: ignore[arg-type]
    )


def _render(monkeypatch, tmp_path, immich: RestartingImmich, **asked: object) -> RunMetadata:
    """Make the film through the real render, and return the run it recorded."""
    use(monkeypatch, immich)
    with SyncImmichClient("http://immich.test:2283", "test-key") as client:
        params = _params(tmp_path, client, **asked)
        try:
            generate_memory(params)
        finally:
            assert client.outage_watch is None
    return _last_run(params)


def _last_run(params: GenerationParams) -> RunMetadata:
    return RunDatabase(open_store(params.config)).list_runs(limit=1)[0]


@pytest.mark.feature("render.outlives-immich-restart")
def test_a_restart_costs_the_film_nothing_and_the_wait_shows(monkeypatch, tmp_path, clock, footage):
    immich = RestartingImmich(clock, away=(0, 7 * MINUTE), content=lambda _shot: footage)
    said: list[str] = []

    run = _render(
        monkeypatch,
        tmp_path,
        immich,
        progress_callback=lambda _phase, _done, message: said.append(message),
    )

    assert run.status == "completed"
    assert run.output_duration_seconds == pytest.approx(5, abs=0.6)
    assert run.clips_selected == 3
    assert lost_shot_warnings(run.warnings) == []
    assert any(message.startswith("stage.immich.waiting?waited=") for message in said)
    waits = [event["message"] for event in run.phase_events if "Immich" in event["message"]]
    assert "Immich stopped answering: waiting for it, 0 of at most 15 minutes" in waits


def _goes_away_after(immich: RestartingImmich, footage: bytes, shot: str):
    """Serves ``shot``, then never answers again."""

    def content(asset_id: str) -> bytes:
        if asset_id == shot:
            immich.away = (0, FOREVER)
        return footage

    return content


def _one_shot_then_gone(clock: OutageClock, footage: bytes) -> RestartingImmich:
    immich = RestartingImmich(clock)
    immich.content = _goes_away_after(immich, footage, SHOTS[0])
    return immich


@pytest.mark.feature("render.outlives-immich-restart")
def test_a_film_somebody_asked_for_is_finished_and_says_what_is_missing(
    monkeypatch, tmp_path, clock, footage
):
    # One worker, so exactly one shot arrives before Immich goes.
    monkeypatch.setattr(
        "immich_memories.processing.memory_budget.source_prepare_workers",
        lambda _asked: (1, "one at a time"),
    )

    run = _render(monkeypatch, tmp_path, _one_shot_then_gone(clock, footage))

    assert run.status == "completed"
    assert run.output_path is not None
    assert Path(run.output_path).is_file()
    assert lost_shot_warnings(run.warnings) == ["warn.shots_missing?count=2&planned=3"]


@pytest.mark.feature("render.outlives-immich-restart")
def test_a_film_automation_chose_is_not_made_with_shots_missing(
    monkeypatch, tmp_path, clock, footage
):
    monkeypatch.setattr(
        "immich_memories.processing.memory_budget.source_prepare_workers",
        lambda _asked: (1, "one at a time"),
    )
    immich = _one_shot_then_gone(clock, footage)
    use(monkeypatch, immich)

    with SyncImmichClient("http://immich.test:2283", "test-key") as client:
        params = _params(tmp_path, client, chosen_by_automation=True, upload_enabled=True)
        with pytest.raises(GenerationError, match="2 of 3 shots are missing from this film"):
            generate_memory(params)

    run = _last_run(params)
    assert run.status == "failed"
    assert lost_shot_warnings(run.warnings) == ["warn.shots_missing?count=2&planned=3"]
    assert run.delivery_status.value == "not_requested"
    assert not list(tmp_path.glob("film_*"))


@pytest.mark.parametrize("chosen", [True, False], ids=["automatic", "asked"])
@pytest.mark.feature("render.outlives-immich-restart")
def test_one_bad_file_drops_its_shot_and_never_the_film(
    monkeypatch, tmp_path, clock, footage, chosen
):
    immich = RestartingImmich(clock, bad={SHOTS[1]: 404}, content=lambda _shot: footage)

    run = _render(monkeypatch, tmp_path, immich, chosen_by_automation=chosen)

    assert run.status == "completed"
    assert run.clips_selected == 2
    assert lost_shot_warnings(run.warnings) == []
    assert clock.now < MINUTE


def test_one_bad_photo_drops_its_shot_too(monkeypatch, tmp_path, clock, footage):
    immich = RestartingImmich(clock, bad={SHOTS[1]: 404}, content=lambda _shot: footage)
    use(monkeypatch, immich)

    with SyncImmichClient("http://immich.test:2283", "test-key") as client:
        params = _params(tmp_path, client)
        params.clips[1].asset.type = AssetType.IMAGE
        generate_memory(params)

    assert _last_run(params).clips_selected == 2


def test_a_burst_that_lost_its_motion_counts_as_lessened(monkeypatch, tmp_path, clock):
    from immich_memories.api.outage import OutageWatch
    from immich_memories.processing.assembly_config import AssemblyClip

    use(monkeypatch, RestartingImmich(clock, away=(0, FOREVER)))
    burst = make_clip(SHOTS[0])
    burst.live_burst_video_ids = [SHOTS[1], SHOTS[2]]
    watch = OutageWatch()
    with SyncImmichClient("http://immich.test:2283", "test-key") as client:
        client.ride_out_outages(watch)
        with pytest.raises(Exception, match="refused"):
            client.download_asset(SHOTS[2], tmp_path / "part.mov")

    still = AssemblyClip(path=tmp_path / "still.mp4", duration=2.0, asset_id=SHOTS[0])
    lost = shots_lost_to_outage([burst], [still], watch)

    assert lost.warnings() == ["warn.shots_lessened?count=1&planned=1"]


@pytest.mark.parametrize("url", ["http://immich.test:2283", "https://immich.test"])
@pytest.mark.parametrize("photo", [False, True], ids=["video", "photo"])
def test_the_runs_warnings_name_no_server_and_no_picture(
    monkeypatch, tmp_path, clock, footage, photo, url
):
    """What an outage logs is kept on the run, which the page and the notice then show."""
    monkeypatch.setattr(
        "immich_memories.processing.memory_budget.source_prepare_workers",
        lambda _asked: (1, "one at a time"),
    )
    use(monkeypatch, _one_shot_then_gone(clock, footage))
    with SyncImmichClient(url, "test-key") as client:
        params = _params(tmp_path, client)
        if photo:
            params.clips[1].asset.type = AssetType.IMAGE
        store = open_store(params.config)
        with observe_run(store, source="manual", capture_system=False) as tracker:
            record_config(params.config, {})
            generate_memory(params, run_tracker=tracker)
            # A read outside the film names the server in its error, a bare host included.
            with pytest.raises(ImmichAPIError) as refused:
                client.get_current_user()
            logger = logging.getLogger("immich_memories.test")
            logger.warning("No profile: %s", refused.value)
            with pytest.raises(httpx.ConnectError):
                client.download_asset(SHOTS[0], tmp_path / "again.mov")
            logger.warning("Skipped %s", SHOTS[0])

    run = RunDatabase(store).get_run(tracker.run_id)
    assert run is not None
    assert lost_shot_warnings(run.warnings) == ["warn.shots_missing?count=2&planned=3"]
    said = "\n".join(run.warnings)
    assert "Skipped [id]" in said
    assert "No profile: Request failed: cannot reach [address]" in said
    assert "immich.test" not in said
    assert "00000000-" not in said
    assert "retrying" not in said
