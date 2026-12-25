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
import time
from collections.abc import Iterator
from contextlib import contextmanager

import httpx

MOCK_VERSION = "0.3.4"
SERVER_AUTHLIB = "1.9.12"
START_TIMEOUT_SECONDS = 120


class IsolatedProvider:
    def __init__(self, port: int) -> None:
        self.server_port = port


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextmanager
def isolated_oidc_provider() -> Iterator[IsolatedProvider]:
    """Start the mock on a free port; stop it when the block ends."""
    uvx = shutil.which("uvx")
    if uvx is None:
        raise RuntimeError("uvx is needed to run the OIDC test provider in its own environment")
    port = _free_port()
    process = subprocess.Popen(  # noqa: S603
        [
            uvx,
            "--quiet",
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
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + START_TIMEOUT_SECONDS
        url = f"http://localhost:{port}/.well-known/openid-configuration"
        while True:
            if process.poll() is not None:
                raise RuntimeError("the OIDC test provider exited before it answered")
            try:
                if httpx.get(url, timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError("the OIDC test provider did not answer in time")
            time.sleep(0.3)
        yield IsolatedProvider(port)
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
