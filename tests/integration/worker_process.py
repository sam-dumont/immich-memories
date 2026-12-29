"""A render worker as it is deployed: its own entry point in its own process, with its own store."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

__all__ = ["render_worker"]

REPO = Path(__file__).resolve().parents[2]
WORKER_PACKAGE = REPO / "services" / "render-worker"


@contextmanager
def render_worker(
    directory: Path,
    immich_url: str,
    token: str,
    *,
    before: str = "",
    env: Mapping[str, str] | None = None,
) -> Iterator[str]:
    """Runs a worker for this Immich and yields its URL. `before` is Python its process runs
    first, for a test that swaps a seam of its own, and `env` adds to its environment."""
    directory.mkdir(parents=True)
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("IMMICH_MEMORIES_")
    } | {
        "PYTHONPATH": os.pathsep.join([str(WORKER_PACKAGE), str(REPO)]),
        "IMMICH_MEMORIES_DATABASE_URL": f"sqlite:///{directory / 'worker-store.db'}",
        "IMMICH_MEMORIES_RENDER_WORKER_TOKEN": token,
        "IMMICH_MEMORIES_RENDER_WORKER_IMMICH_URL": immich_url,
        "IMMICH_MEMORIES_RENDER_WORKER_DIRECTORY": str(directory),
        "IMMICH_MEMORIES_RENDER_WORKER_HOST": "127.0.0.1",
        "IMMICH_MEMORIES_RENDER_WORKER_PORT": str(port),
    }
    start = ["-m", "immich_memories_render_worker"]
    if before:
        module = 'import runpy\nrunpy.run_module("immich_memories_render_worker", None, "__main__")'
        start = ["-c", f"{before}\n{module}"]
    log_path = directory / "worker.log"
    with log_path.open("w") as log:
        process = subprocess.Popen(  # noqa: S603 -- the worker's own entry point
            [sys.executable, *start],
            env=environment | dict(env or {}),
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


def _free_port() -> int:
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        return reserved.getsockname()[1]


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
