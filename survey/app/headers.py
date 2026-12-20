"""Security headers on every response, the static files and the errors included."""

from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.metrics import Metrics, Reason

# The ALTCHA widget solves its proof of work in a Web Worker built from a blob: URL, and falls
# back to a data: URL when the browser refuses that one. Current browsers read worker-src; older
# Safari reads child-src for workers, so both carry the same list. Only our own script (script-src
# 'self', no inline code) can create those workers, so this adds no way to run foreign code.
# Everything else stays same-origin or closed.
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; img-src 'self' data:; worker-src 'self' blob: data:; "
    "child-src 'self' blob: data:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
DENIED_FEATURES = (
    "accelerometer", "autoplay", "bluetooth", "camera", "clipboard-read", "display-capture",
    "geolocation", "gyroscope", "hid", "magnetometer", "microphone", "midi", "payment",
    "publickey-credentials-get", "serial", "usb", "xr-spatial-tracking",
)  # fmt: skip
# The service is HTTPS only in production, so browsers may remember that. The proxy in front may
# set the same header; the browser takes either. No includeSubDomains: this is one host.
HEADERS = {
    "Content-Security-Policy": CSP,
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": ", ".join(f"{name}=()" for name in DENIED_FEATURES),
    "Strict-Transport-Security": "max-age=31536000",
}


MAX_HEADER_BYTES = 16 * 1024  # names and values together: far above any browser's request


class HeaderCap:
    """431 for a request whose headers pass 16 KB.

    uvicorn's own cap (h11_max_incomplete_event_size) only measures a header block that arrives in
    pieces; on a fast connection asyncio hands over up to 256 KB in one read and none of it is
    checked. This is the bound the app holds itself to, and the proxy in front should hold it lower.
    """

    def __init__(self, app: ASGIApp, metrics: Metrics | None = None) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and (
            sum(len(name) + len(value) + 4 for name, value in scope["headers"]) > MAX_HEADER_BYTES
        ):
            if self.metrics:
                self.metrics.refuse(Reason.HEADER_TOO_LARGE)
            body = b'{"error":"Request headers too large."}'
            headers = [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ]
            await send({"type": "http.response.start", "status": 431, "headers": headers})
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


class SecurityHeaders:
    """Pure ASGI, so it sees what the router, the static handler and the error paths send."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                present = {name.lower() for name, _ in message["headers"]}
                extra = dict(HEADERS)
                if not scope["path"].startswith("/static/"):
                    extra["Cache-Control"] = "no-store"
                message["headers"] = [
                    *message["headers"],
                    *(
                        (name.lower().encode(), value.encode())
                        for name, value in extra.items()
                        if name.lower().encode() not in present
                    ),
                ]
            await send(message)

        await self.app(scope, receive, with_headers)
