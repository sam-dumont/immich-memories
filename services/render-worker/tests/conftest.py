"""One place that builds a job envelope the way an app holding a certified cut would."""

import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest

WORKER_TOKEN = uuid4().hex
AUTH = {"Authorization": f"Bearer {WORKER_TOKEN}"}
_PLACEHOLDER = {"policy": {}, "timeline": {}, "source_ids": ["x"], "sha256": "0" * 64}
_WORKER_ENV = pytest.StashKey[dict[str, str]]()


def pytest_configure(config: pytest.Config) -> None:
    """Prepare a home for this process without changing a sibling suite's environment."""
    # Direct pytest runs only have the service on their import path.
    with pytest.MonkeyPatch.context() as imports:
        imports.syspath_prepend(str(Path(__file__).resolve().parents[3]))
        from tests.home_seal import home_variables

    session = TemporaryDirectory(prefix="immich-memories-pytest-")
    config.add_cleanup(session.cleanup)
    root = Path(session.name)
    home = root / "home"
    home.mkdir()
    config.stash[_WORKER_ENV] = home_variables(home) | {
        "IMMICH_MEMORIES_DATABASE_URL": f"sqlite:///{root / 'store.db'}",
    }


@contextmanager
def _worker_home(config):
    with pytest.MonkeyPatch.context() as patch:
        for key in list(os.environ):
            if key.startswith("IMMICH_MEMORIES_") or key in ("IMMICH_URL", "IMMICH_API_KEY"):
                patch.delenv(key)
        for key, value in config.stash[_WORKER_ENV].items():
            patch.setenv(key, value)
        yield Path(config.stash[_WORKER_ENV]["HOME"])


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(collector):
    """Imports can read config before the first fixture runs."""
    with _worker_home(collector.config):
        return (yield)


@pytest.fixture(scope="module", autouse=True)
def worker_home(pytestconfig):
    """Cover worker fixtures and child processes, whatever markers the run selected."""
    with _worker_home(pytestconfig) as home:
        assert Path.home() == home
        yield home


@pytest.fixture(autouse=True)
def isolated_store(tmp_path_factory, monkeypatch):
    """Point the store at a fresh file per test, never the developer's ~/.immich-memories."""
    from immich_memories.db import close_stores

    database = tmp_path_factory.mktemp("store") / "store.db"
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", f"sqlite:///{database}")
    yield
    close_stores()


def render_request_body(
    *,
    clips=None,
    memory_key="a-memory",
    target_duration_seconds=30.0,
    api_key="private-immich-test-key",
    url="http://immich.invalid",
    titles=None,
    certified_content_intervals=None,
    output=None,
    options=None,
    memory=None,
    plan=None,
    places=None,
):
    """Return a submittable body whose binding really was computed over its own cut."""
    from immich_memories_render_worker.admission import envelope_policy
    from immich_memories_render_worker.models import RenderRequest

    from immich_memories.processing.editorial_timing import bind_editorial_timeline

    clips = clips or [{"asset_id": str(uuid4()), "start": 0, "end": 1, "render_mode": "motion"}]
    shown = places or {}
    body = {
        "memory_key": memory_key,
        "immich": {"url": url, "api_key": api_key},
        "plan": {"clips": clips} | (plan or {}),
        "memory": {"target_duration_seconds": target_duration_seconds} | (memory or {}),
        "titles": titles or {},
        "options": options or {},
        "places": {
            "shots": {
                clip["asset_id"]: {"name": None, "caption": None} | shown.get(clip["asset_id"], {})
                for clip in clips
            }
        },
        "timing": _PLACEHOLDER,
        "certified_content_intervals": certified_content_intervals or {},
    }
    if output is not None:
        body["output"] = output
    policy = envelope_policy(RenderRequest.model_validate(body))
    timeline = policy.resolve(
        [{"asset_id": clip["asset_id"], "seconds": clip["end"] - clip["start"]} for clip in clips],
        {clip["asset_id"]: _Source(clip["end"] - clip["start"]) for clip in clips},
    )
    body["timing"] = bind_editorial_timeline(policy, timeline, [clip["asset_id"] for clip in clips])
    return body


class _Source:
    """The two attributes the timeline planner reads off a selected source."""

    def __init__(self, seconds: float):
        self.duration_seconds = seconds
        self.duration = seconds
        self.file_created_at = None
        self.is_photo = False


def stub_artifact(directory, *, encoder="libx264", size="32x32", seconds=1, **extra):
    """A real, tiny, plan-conformant mp4, so the output contract has something to accept."""
    import subprocess

    from immich_memories_render_worker.renderer import RenderArtifact

    from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec

    path = directory / "source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=blue:s={size}:r=30:d={seconds}",
            "-vf",
            "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-color_trc",
            "bt709",
            "-color_primaries",
            "bt709",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return RenderArtifact(
        path,
        EncodingPlan(
            codec=OutputCodec.H264,
            encoder=encoder,
            encoder_args=("-c:v", encoder),
            target_transfer=HdrTransfer.NONE,
            tone_map_to_sdr=False,
            pixel_format="yuv420p",
            container="mp4",
        ),
        **extra,
    )


def worker_app(tmp_path, renderer, **settings):
    from immich_memories_render_worker.app import create_app
    from immich_memories_render_worker.settings import WorkerSettings

    return create_app(
        WorkerSettings(
            token=WORKER_TOKEN, immich_url="http://immich.invalid", directory=tmp_path, **settings
        ),
        renderer=renderer,
    )


@contextmanager
def running_worker(directory, immich_url):
    """Run the real entry point: CUDA initialization belongs to its own process and lane."""
    import socket
    import subprocess
    import sys

    directory.mkdir(parents=True)
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    environment = os.environ | {
        "IMMICH_MEMORIES_RENDER_WORKER_TOKEN": WORKER_TOKEN,
        "IMMICH_MEMORIES_RENDER_WORKER_IMMICH_URL": immich_url,
        "IMMICH_MEMORIES_RENDER_WORKER_DIRECTORY": str(directory),
        "IMMICH_MEMORIES_RENDER_WORKER_HOST": "127.0.0.1",
        "IMMICH_MEMORIES_RENDER_WORKER_PORT": str(port),
    }
    with (directory / "worker.log").open("w") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "immich_memories_render_worker"],
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            _wait_for_worker(process, url)
            yield url
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _wait_for_worker(process, url):
    import time

    import httpx

    with httpx.Client(trust_env=False, timeout=1) as client:
        for _ in range(450):
            if process.poll() is not None:
                raise RuntimeError("Worker exited during startup; inspect worker.log")
            try:
                if client.get(f"{url}/health", headers=AUTH).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
    raise RuntimeError("Worker startup timed out; inspect worker.log")
