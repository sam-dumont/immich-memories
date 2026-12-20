"""A second, tiny server for the metrics, on its own port.

It answers `GET /metrics` and nothing else (404), reads at most a few KB, closes every connection
after one answer, keeps only a handful open at once and logs nothing. It must be reachable from the
monitoring system only: never route it through the Ingress or the public Service.
"""

from __future__ import annotations

import asyncio

from app.metrics import Metrics

MAX_REQUEST_BYTES = 8 * 1024
MAX_CONNECTIONS = 8
READ_TIMEOUT_S = 5.0


def response(status: str, body: bytes, content_type: str = "text/plain; charset=utf-8") -> bytes:
    head = (
        f"HTTP/1.1 {status}\r\nContent-Type: {content_type}\r\n"
        f"Content-Length: {len(body)}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n"
    )
    return head.encode() + body


async def start_metrics_server(
    metrics: Metrics, host: str, port: int, timeout_s: float = READ_TIMEOUT_S
) -> asyncio.Server:
    open_now = 0

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal open_now
        if open_now >= MAX_CONNECTIONS:
            writer.close()
            return
        open_now += 1
        try:
            async with asyncio.timeout(timeout_s):
                head = await reader.readuntil(b"\r\n\r\n")
            line = head.split(b"\r\n", 1)[0]
            if line in (b"GET /metrics HTTP/1.1", b"GET /metrics HTTP/1.0"):
                body = metrics.render().encode()
                writer.write(response("200 OK", body, "text/plain; version=0.0.4; charset=utf-8"))
            else:
                writer.write(response("404 Not Found", b"Not found.\n"))
            await writer.drain()
        except Exception:  # noqa: S110
            pass  # too big, too slow or hung up: close quietly, log nothing
        finally:
            open_now -= 1
            writer.close()

    return await asyncio.start_server(handle, host, port, limit=MAX_REQUEST_BYTES)
