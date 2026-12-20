"""A two-owner native film rendered on the render worker, then rendered again from its run.

The gate's primary and partner each own part of the fixture month. `generate --accounts
primary,partner` with native sharing on picks the cut, the render worker draws it, and
`runs render` draws the same run again. A recording proxy in front of Immich notes which
account read each original, so the test sees the keys the worker really used.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import yaml
from tests.e2e.fake_library import MONTH, YEAR
from tests.integration.immich_gate.seed import write_config
from tests.integration.native_sharing.recording_proxy import RecordingProxy, recording_proxy

REPO = Path(__file__).resolve().parents[3]
WORKER_PACKAGE = REPO / "services" / "render-worker"
CLI = Path(sys.executable).parent / "immich-memories"


@pytest.fixture
def gate_state() -> dict:
    path = os.environ.get("IMMICH_SHARING_STATE")
    if not path:
        pytest.skip("Set IMMICH_SHARING_STATE to the disposable sharing probe state")
    return json.loads(Path(path).read_text())


@pytest.fixture
def store_env(tmp_path) -> Iterator[dict[str, str]]:
    """The store the app's CLI runs share: a SQLite file, or a fresh PostgreSQL schema."""
    from tests.store.backends import drop_schema

    url = os.environ.get("IMMICH_SHARING_DATABASE_URL")
    if not url:
        yield {"IMMICH_MEMORIES_DATABASE_URL": f"sqlite:///{tmp_path / 'store.db'}"}
        return
    schema = f"worker_{uuid4().hex[:12]}"
    try:
        yield {"IMMICH_MEMORIES_DATABASE_URL": url, "IMMICH_MEMORIES_DATABASE_SCHEMA": schema}
    finally:
        drop_schema(url, schema)


def _owners(state: dict) -> dict[str, str]:
    """Asset id -> the account that owns it in the seed."""
    owners = dict.fromkeys(state["primary_assets"], "primary")
    owners |= dict.fromkeys(state["partner_assets"], "partner")
    for account, assets in state["off_timeline"].items():
        owners |= dict.fromkeys(assets.values(), account)
    first, second = state["near_pair"]
    return owners | {first: "primary", second: "partner"}


def _free_port() -> int:
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        return reserved.getsockname()[1]


@contextmanager
def _render_worker(directory: Path, immich_url: str, token: str) -> Iterator[str]:
    """The worker's own entry point in its own process, with its own store, as deployed."""
    directory.mkdir(parents=True)
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("IMMICH_MEMORIES_")
    } | {
        "PYTHONPATH": str(WORKER_PACKAGE),
        "IMMICH_MEMORIES_DATABASE_URL": f"sqlite:///{directory / 'worker-store.db'}",
        "IMMICH_MEMORIES_RENDER_WORKER_TOKEN": token,
        "IMMICH_MEMORIES_RENDER_WORKER_IMMICH_URL": immich_url,
        "IMMICH_MEMORIES_RENDER_WORKER_DIRECTORY": str(directory),
        "IMMICH_MEMORIES_RENDER_WORKER_HOST": "127.0.0.1",
        "IMMICH_MEMORIES_RENDER_WORKER_PORT": str(port),
    }
    log_path = directory / "worker.log"
    with log_path.open("w") as log:
        process = subprocess.Popen(  # noqa: S603 -- the worker's own entry point
            [sys.executable, "-m", "immich_memories_render_worker"],
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            _wait_until_ready(process, url, token)
            yield url
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _wait_until_ready(process: subprocess.Popen, url: str, token: str) -> None:
    with httpx.Client(trust_env=False, timeout=1) as client:
        for _ in range(600):
            if process.poll() is not None:
                pytest.fail("The render worker exited during startup; see its worker.log")
            try:
                health = client.get(f"{url}/health", headers={"Authorization": f"Bearer {token}"})
                if health.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
    pytest.fail("The render worker did not start; see its worker.log")


def _household_config(tmp_path: Path, immich_url: str, state: dict, worker: str, token: str):
    """The gate's rules-tier config, as a two-owner household rendering on the worker."""
    path = write_config(Path.home(), immich_url, state["keys"]["primary"])
    config = yaml.safe_load(path.read_text())
    config["immich"]["native_sharing"] = True
    config["immich"]["accounts"] = {
        "partner": {"url": immich_url, "api_key": state["keys"]["partner"]}
    }
    config["output"]["directory"] = str(tmp_path / "output")
    config["cache"] = {
        "directory": str(tmp_path / "cache"),
        "database": str(tmp_path / "cache" / "gate.db"),
    }
    config["render"] = {"worker_base_url": worker, "worker_token": token}
    target = tmp_path / "config.yaml"
    target.write_text(yaml.safe_dump(config, sort_keys=False))
    target.chmod(0o600)
    return target


def _cli(config: Path, store: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    # WHY: a developer's provider variables would point the run at their own library;
    # upload and notifications stay off whatever the config says.
    env = {key: value for key, value in os.environ.items() if not key.startswith("IMMICH_")}
    env |= store | {
        "IMMICH_MEMORIES_UPLOAD__ENABLED": "false",
        "IMMICH_MEMORIES_NOTIFICATIONS__ENABLED": "false",
    }
    return subprocess.run(  # noqa: S603 -- our own CLI, fixed argv
        [str(CLI), "--config", str(config), *args],
        capture_output=True,
        text=True,
        timeout=1800,
        env=env,
        check=False,
    )


def _jobs(worker_directory: Path) -> list[dict]:
    """The worker's job records, oldest first."""
    records = [json.loads(p.read_text()) for p in worker_directory.rglob("records/*.json")]
    return sorted(records, key=lambda record: record["submitted_at"])


def _window(job: dict) -> tuple[float, float]:
    start, end = (
        datetime.fromisoformat(job[key]).timestamp() for key in ("submitted_at", "finished_at")
    )
    return start, end


def _film(output: Path, run_id: str) -> Path:
    (metadata,) = [
        path
        for path in output.rglob("run_metadata.json")
        if json.loads(path.read_text())["run_id"] == run_id
    ]
    record = json.loads(metadata.read_text())
    assert record["status"] == "completed"
    film = Path(record["output_path"])
    assert film.stat().st_size > 0
    return film


def _seconds(film: Path) -> float:
    probe = subprocess.run(  # noqa: S603 -- ffprobe on our own film
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(film)],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(probe.stdout)


def _worker_reads(proxy: RecordingProxy, job: dict) -> dict[str, str]:
    """Each original the worker read during one job, by the one account it used."""
    reads = proxy.originals(*_window(job))
    assert all(len(accounts) == 1 for accounts in reads.values()), reads
    return {asset: next(iter(accounts)) for asset, accounts in reads.items()}


def _planned_routes(cache: Path) -> dict[str, str]:
    """The saved cut the rerun reads: each clip's asset and the account that owns it."""
    (inputs,) = cache.rglob("attempts/*/render-inputs.private.json")
    clips = json.loads(inputs.read_text())["clips"]
    return {clip["asset"]["id"]: clip["asset"]["access_accounts"][0] for clip in clips}


def test_a_two_owner_film_renders_and_rerenders_on_the_worker_through_each_owners_key(
    tmp_path, gate_state, store_env
):
    owners = _owners(gate_state)
    token = secrets.token_hex(32)
    keys = {name: gate_state["keys"][name] for name in ("primary", "partner", "outside")}
    with ExitStack() as running:
        immich_url, proxy = running.enter_context(recording_proxy(gate_state["url"], keys))
        worker = running.enter_context(_render_worker(tmp_path / "worker", immich_url, token))
        config = _household_config(tmp_path, immich_url, gate_state, worker, token)
        fetched = _cli(config, store_env, "models", "fetch")
        assert fetched.returncode == 0, (fetched.stdout + fetched.stderr)[-4000:]
        made = _cli(
            config,
            store_env,
            "generate",
            "--memory-type",
            "monthly_highlights",
            "--year",
            str(YEAR),
            "--month",
            str(MONTH),
            "--accounts",
            "primary,partner",
            "--include-photos",
            "--no-music",
            "--no-upload-to-immich",
        )
        assert made.returncode == 0, (made.stdout + made.stderr)[-4000:]
        (first,) = _jobs(tmp_path / "worker")
        (metadata,) = (tmp_path / "output").rglob("run_metadata.json")
        run_id = json.loads(metadata.read_text())["run_id"]
        film = _film(tmp_path / "output", run_id)

        again = _cli(
            config, store_env, "runs", "render", run_id, "--no-music", "--no-upload-to-immich"
        )
        assert again.returncode == 0, (again.stdout + again.stderr)[-4000:]
        jobs = _jobs(tmp_path / "worker")

    planned = _planned_routes(tmp_path / "cache")
    # The plan routes every clip to the account that owns it, and the cut needs both.
    assert planned == {asset: owners[asset] for asset in planned}
    assert set(planned.values()) == {"primary", "partner"}

    # Each render is a worker job of its own, and each read every original of the cut
    # through its owner's key: the primary's with the primary key, the partner's with the
    # partner key, the rerun with the same keys as the first render.
    assert len(jobs) == 2, [job["state"] for job in jobs]
    assert jobs[0]["job_id"] == first["job_id"]
    renders = [_worker_reads(proxy, job) for job in jobs]
    assert renders[0] == planned
    assert renders[1] == renders[0]

    # Nothing in the whole test read an original through another account's key.
    every = proxy.originals()
    assert {asset: {owners[asset]} for asset in every} == every
    # Every request carried the primary's or the partner's key: none the outsider's, none bare.
    assert {read.account for read in proxy.reads} <= {"primary", "partner"}

    # Both renders left a film of the cut's length.
    films = sorted((tmp_path / "output").rglob("*.mp4"))
    assert film in films
    assert len(films) == 2, films
    assert all(_seconds(path) > 10 for path in films)
