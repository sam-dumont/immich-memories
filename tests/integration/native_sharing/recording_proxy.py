"""A pass-through proxy in front of the gate's Immich that notes which account read what.

The app and the render worker must name the same Immich URL (the worker refuses a cut for
another server), so both read through this proxy. Each request is noted by the account its
key belongs to, never by the key itself.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

# Hop-by-hop headers, and the ones the proxy recomputes for the body it writes.
_DROPPED = frozenset(
    {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "host"}
)


@dataclass(frozen=True)
class Read:
    """One request the proxy passed on: when, what, and through whose account."""

    at: float
    method: str
    path: str
    account: str


class RecordingProxy:
    """The reads one test made, in order, by account name."""

    def __init__(self, upstream: str, accounts: Mapping[str, str]):
        self.upstream = upstream.rstrip("/")
        self._account_of_key = {key: name for name, key in accounts.items()}
        self.reads: list[Read] = []
        self._lock = threading.Lock()

    def note(self, method: str, path: str, key: str | None) -> None:
        account = self._account_of_key.get(key or "", "unknown")
        with self._lock:
            self.reads.append(Read(time.time(), method, path, account))

    def originals(self, since: float = 0.0, until: float = float("inf")) -> dict[str, set[str]]:
        """Asset id -> the accounts its original was read through, in a time window."""
        found: dict[str, set[str]] = {}
        with self._lock:
            reads = list(self.reads)
        for read in reads:
            parts = read.path.split("?")[0].strip("/").split("/")
            original = parts[:2] == ["api", "assets"] and parts[3:] == ["original"]
            if original and since <= read.at <= until:
                found.setdefault(parts[2], set()).add(read.account)
        return found


def _handler(proxy: RecordingProxy, client: httpx.Client) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args) -> None:
            """Silent: a request line is no use in a test log."""

        def _forward(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else None
            headers = {k: v for k, v in self.headers.items() if k.lower() not in _DROPPED}
            proxy.note(self.command, self.path, self.headers.get("x-api-key"))
            request = client.build_request(
                self.command, f"{proxy.upstream}{self.path}", headers=headers, content=body
            )
            response = client.send(request, stream=True)
            try:
                self.send_response(response.status_code)
                for key, value in response.headers.multi_items():
                    if key.lower() not in _DROPPED | {"content-length"}:
                        self.send_header(key, value)
                # Raw bytes: the encoding header passes through with them.
                content = b"".join(response.iter_raw())
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(content)
            finally:
                response.close()

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = _forward

    return Handler


@contextmanager
def recording_proxy(
    upstream: str, accounts: Mapping[str, str]
) -> Iterator[tuple[str, RecordingProxy]]:
    """Serve a recording proxy on a free loopback port; yields its URL and its record."""
    proxy = RecordingProxy(upstream, accounts)
    # WHY: no environment proxy may sit between the gate and its Immich.
    with httpx.Client(timeout=120, trust_env=False) as client:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(proxy, client))
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", proxy
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
