"""The internet of the event slices: a search site, one event page and a language model.

One server of the test's own plays all three, over HTTP, and keeps what it was asked.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs


@dataclass
class EventWeb:
    url: str
    event: str
    page: str
    # The search site: "answers", "refuses", is "slow" or "trickles".
    search: str = "answers"
    questions: list[str] = field(default_factory=list)


@contextmanager
def event_web(event: str, page: str) -> Iterator[EventWeb]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 -- the name http.server calls
            said = self.rfile.read(int(self.headers["Content-Length"])).decode()
            if not self.path.startswith("/html"):
                content = json.dumps({"events": [web.event]})
                message = {"role": "assistant", "content": content}
                choice = {"index": 0, "message": message, "finish_reason": "stop"}
                self._send(json.dumps({"choices": [choice]}), "application/json")
                return
            web.questions.append(parse_qs(said)["q"][0])
            if web.search == "refuses":
                self._send("anomaly-modal", "text/html", 202)
                return
            if web.search == "trickles":
                self._trickle()
                return
            if web.search == "slow":
                time.sleep(15)
            self._send(
                f'<div class="result"><a class="result__a" href="{web.url}/event">{web.event}</a>'
                f'<a class="result__snippet">{web.event}</a></div>',
                "text/html",
            )

        def do_GET(self) -> None:  # noqa: N802 -- the name http.server calls
            self._send(f"<html><body><p>{web.page}</p></body></html>", "text/html")

        def _trickle(self) -> None:
            """A byte now and then for ten minutes: no single read of it is ever late."""
            self.send_response(200)
            self.end_headers()
            with suppress(OSError):  # The client hung up, as it should.
                for _ in range(1200):
                    self.wfile.write(b".")
                    self.wfile.flush()
                    time.sleep(0.5)

        def _send(self, text: str, kind: str, status: int = 200) -> None:
            body = text.encode()
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    web = EventWeb(f"http://127.0.0.1:{server.server_port}", event, page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield web
    finally:
        server.shutdown()
        server.server_close()
