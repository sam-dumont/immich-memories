"""One deadline for a whole HTTP request: its headers, its body and all.

httpx times each read on its own, so a server that sends a byte now and then holds a request for
as long as it likes. Here the connection is shut when the time is up, whatever was being read.
"""

from __future__ import annotations

import socket
import time
from collections.abc import Generator, Mapping
from contextlib import contextmanager, suppress
from threading import TIMEOUT_MAX, Timer
from typing import Any

import httpx

__all__ = ["TooLate", "answer_by"]


class TooLate(httpx.TimeoutException):
    """The answer was not all there when its time was up."""


class _Connection:
    """The connection of one request, shut at `until` whatever it is in the middle of."""

    def __init__(self, until: float) -> None:
        self._until = until
        self._open: list[socket.socket] = []

    def watch(self, event: str, about: Mapping[str, Any]) -> None:
        """httpcore's trace of the request: takes hold of the connection once there is one."""
        if event == "connection.connect_tcp.complete":
            # A copy: TLS takes the socket itself over, and shutting either ends both.
            self._open.append(about["return_value"].get_extra_info("socket").dup())
            if time.monotonic() > self._until:
                self._shut()

    def _shut(self) -> None:
        for connection in self._open:
            with suppress(OSError):  # The other side was faster.
                connection.shutdown(socket.SHUT_RDWR)

    @contextmanager
    def timed(self) -> Generator[None]:
        timer = Timer(min(self._until - time.monotonic(), TIMEOUT_MAX), self._shut)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            timer.join()
            for connection in self._open:
                connection.close()


@contextmanager
def answer_by(
    until: float,
    client: httpx.Client,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    **options: Any,
) -> Generator[httpx.Response]:
    """`client.stream`, over by `until` (on the monotonic clock) or `TooLate`. Read the body inside
    the block: one that was cut short is never taken for a whole one.

    Looking up the host's name and connecting keep the time limits they have.
    """
    if time.monotonic() >= until:
        raise TooLate("no time left to ask")
    connection = _Connection(until)
    # A connection of its own, so that this request's deadline shuts no other.
    alone = {**(headers or {}), "Connection": "close"}
    trace = {"trace": connection.watch}
    try:
        with (
            connection.timed(),
            client.stream(method, url, headers=alone, extensions=trace, **options) as answer,
        ):
            yield answer
    except httpx.HTTPError as error:
        if time.monotonic() > until and not isinstance(error, TooLate):
            raise TooLate("the answer took too long") from error
        raise
    if time.monotonic() > until:
        raise TooLate("the answer took too long")
