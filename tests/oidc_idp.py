"""A throwaway OpenID Connect provider for tests, run in its own environment.

WHY a separate environment: the provider (oidc-provider-mock) is built on authlib's *server*
side, and authlib 1.10 changed it in ways the mock does not follow (it reads removed request
properties and an ID-token API that moved). The app only uses authlib's *client* side, so the
app runs on the locked authlib while the provider runs on the last one it was written for.
That is also the more honest test: a client talking to a server it shares no code with.

Lift the pins when oidc-provider-mock supports authlib 1.10 (then drop this module and put
`oidc-provider-mock` back in the dev extra). Needs `uv` on PATH and the package index once;
uv caches the environment after that.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import IO

import httpx

MOCK_VERSION = "0.3.4"
SERVER_AUTHLIB = "1.9.12"
# Everything the provider's environment resolves to is as it was on this date, so a new Flask or
# joserfc release cannot change the provider under the tests. Move it with the pins above.
FROZEN_AT = "2026-12-25T00:00:00Z"
START_TIMEOUT_SECONDS = 120
OUTPUT_TAIL_LINES = 40


class IsolatedProvider:
    def __init__(self, port: int) -> None:
        self.server_port = port


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _tail(output: IO[str]) -> str:
    output.flush()
    output.seek(0)
    return "".join(output.readlines()[-OUTPUT_TAIL_LINES:])


@contextmanager
def isolated_oidc_provider() -> Iterator[IsolatedProvider]:
    """Start the mock on a free port; stop it when the block ends."""
    uvx = shutil.which("uvx")
    if uvx is None:
        raise RuntimeError("uvx is needed to run the OIDC test provider in its own environment")
    port = _free_port()
    with tempfile.TemporaryFile(mode="w+") as output:
        yield from _run(uvx, port, output)


def _run(uvx: str, port: int, output: IO[str]) -> Iterator[IsolatedProvider]:
    process = subprocess.Popen(  # noqa: S603
        [
            uvx,
            "--quiet",
            "--exclude-newer",
            FROZEN_AT,
            "--from",
            f"oidc-provider-mock=={MOCK_VERSION}",
            "--with",
            f"authlib=={SERVER_AUTHLIB}",
            "oidc-provider-mock",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdout=output,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.monotonic() + START_TIMEOUT_SECONDS
        url = f"http://localhost:{port}/.well-known/openid-configuration"
        while True:
            if process.poll() is not None:
                raise RuntimeError(
                    "the OIDC test provider exited before it answered:\n" + _tail(output)
                )
            try:
                if httpx.get(url, timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError(
                    "the OIDC test provider did not answer in time:\n" + _tail(output)
                )
            time.sleep(0.3)
        yield IsolatedProvider(port)
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
