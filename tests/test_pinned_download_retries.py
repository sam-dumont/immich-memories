"""A pinned download rides out a temporary server error and still fails on a real one."""

from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError

import pytest

from immich_memories import pinned_download
from immich_memories.pinned_download import fetch_pinned_model
from immich_memories.titles import script_fonts

_BODY = b"synthetic pinned artifact"


@pytest.fixture
def flaky_host():
    """A loopback host that gives the scripted answers in turn, then serves the file.

    An answer is a status, "reset" (hang up before a word) or "cut" (stop halfway).
    """
    answers: list[int | str] = []
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 -- stdlib server interface
            requests.append(self.path)
            answer = answers.pop(0) if answers else 200
            if answer == "reset":
                self.close_connection = True
                self.connection.close()
                return
            status = 200 if answer == "cut" else answer
            self.send_response(status)
            body = _BODY if status == 200 else b"busy"
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[: len(body) // 2] if answer == "cut" else body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/artifact", answers, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture(params=["model", "font"])
def download(request, monkeypatch, tmp_path):
    destination = tmp_path / "artifact"
    digest = hashlib.sha256(_BODY).hexdigest()
    # WHY: skip the real backoff waits; the retry decisions stay real.
    monkeypatch.setattr(pinned_download.time, "sleep", lambda _seconds: None)

    def fetch(url):
        if request.param == "model":
            fetch_pinned_model(url=url, destination=destination, sha256=digest)
        else:
            font = script_fonts.ScriptFont("artifact", digest, len(_BODY))
            # WHY: one synthetic pin on a loopback source; fetching and verification stay real.
            monkeypatch.setattr(script_fonts, "SCRIPT_FONTS", (font,))
            monkeypatch.setattr(script_fonts.ScriptFont, "url", property(lambda _self: url))
            script_fonts.install_script_fonts(tmp_path)
        return destination

    return fetch, destination


@pytest.mark.parametrize("answer", [503, 502, 429, "reset", "cut"])
def test_a_temporary_failure_is_retried_and_the_pin_still_checked(flaky_host, download, answer):
    url, answers, requests = flaky_host
    fetch, destination = download
    answers.append(answer)

    fetch(url)

    assert destination.read_bytes() == _BODY
    assert len(requests) == 2


def test_a_host_busy_for_half_a_minute_is_waited_out(flaky_host, monkeypatch, tmp_path):
    url, answers, _requests = flaky_host
    waited: list[float] = []

    def wait(seconds):
        waited.append(seconds)
        if sum(waited) >= 30:
            answers.clear()

    # WHY: the clock; the host recovers once 30 seconds of waiting have gone by.
    monkeypatch.setattr(pinned_download.time, "sleep", wait)
    answers.extend([503] * 100)

    digest = hashlib.sha256(_BODY).hexdigest()
    fetch_pinned_model(url=url, destination=tmp_path / "artifact", sha256=digest)

    assert (tmp_path / "artifact").read_bytes() == _BODY


def test_a_host_that_stays_busy_fails_after_the_retries(flaky_host, download):
    url, answers, requests = flaky_host
    fetch, destination = download
    answers.extend([503] * 10)

    with pytest.raises(HTTPError):
        fetch(url)

    assert len(requests) == 6
    assert not destination.exists()


def test_a_missing_file_fails_at_once(flaky_host, download):
    url, answers, requests = flaky_host
    fetch, destination = download
    answers.append(404)

    with pytest.raises(HTTPError):
        fetch(url)

    assert len(requests) == 1
    assert not destination.exists()
