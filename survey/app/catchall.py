"""The outermost layer: nothing an inner layer raises ever reaches the server's own logging.

Starlette answers an unhandled error with our 500 and then re-raises it, and uvicorn would print
that exception with its traceback. This swallows it after the response is sent, logging only the
exception type, and answers a plain 500 itself if nothing was sent yet.
"""

from __future__ import annotations

import logging

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.headers import HEADERS
from app.metrics import Metrics, Reason

log = logging.getLogger("survey")


class CatchAll:
    def __init__(self, app: ASGIApp, metrics: Metrics | None = None) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def watching(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, watching)
        except Exception as exc:
            if started:
                return  # the inner layers already answered; this is only starlette's re-raise
            log.error("unhandled %s", type(exc).__name__)  # the type only: never request data
            if self.metrics:
                self.metrics.refuse(Reason.INTERNAL_ERROR)
            headers = [(k.lower().encode(), v.encode()) for k, v in HEADERS.items()]
            headers.append((b"content-type", b"text/plain; charset=utf-8"))
            await send({"type": "http.response.start", "status": 500, "headers": headers})
            await send({"type": "http.response.body", "body": b"Something went wrong."})
