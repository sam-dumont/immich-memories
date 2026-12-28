"""A pinned download rides out a temporary server error and still fails on a real one."""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError

import pytest

from immich_memories import pinned_download
from immich_memories.pinned_download import fetch_pinned_model
from immich_memories.titles import script_fonts

_BODY = b"synthetic pinned artifact"


@contextmanager
def _host():
    """A loopback host that gives the scripted answers in turn, then serves the file.

    An answer is a status, "reset" (hang up before a word), "cut" (stop halfway),
    "other" (a file that is not the pinned one) or "to:<url>" (a redirect).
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
            if isinstance(answer, str) and answer.startswith("to:"):
                self.send_response(302)
                self.send_header("Location", answer.removeprefix("to:"))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            status = 200 if isinstance(answer, str) else answer
            self.send_response(status)
            body = _BODY if status == 200 else b"busy"
            if answer == "other":
                body = b"some other file"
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


@pytest.fixture
def flaky_host():
    with _host() as host:
        yield host


@pytest.fixture
def mirror_host():
    with _host() as host:
        yield host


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
            monkeypatch.setattr(script_fonts.ScriptFont, "mirror_url", property(lambda _self: url))
            script_fonts.install_script_fonts(tmp_path)
        return destination

    return fetch, destination


@pytest.mark.parametrize("answer", [403, 503, 502, 429, "reset", "cut"])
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


@pytest.mark.parametrize("answer", [403, 503])
def test_a_host_that_never_gives_the_file_fails_after_the_retries(flaky_host, download, answer):
    url, answers, requests = flaky_host
    fetch, destination = download
    answers.extend([answer] * 20)

    with pytest.raises(HTTPError):
        fetch(url)

    # Six rounds; a font asks both of its sources in each one.
    assert len(requests) in (6, 12)
    assert not destination.exists()


def test_each_wait_is_longer_than_the_one_before(flaky_host, monkeypatch, tmp_path):
    url, answers, _requests = flaky_host
    waits: list[float] = []
    # WHY: the clock; what is checked is how long each wait would be.
    monkeypatch.setattr(pinned_download.time, "sleep", waits.append)
    answers.extend([403] * 20)

    with pytest.raises(HTTPError):
        fetch_pinned_model(url=url, destination=tmp_path / "artifact", sha256="0" * 64)

    assert len(waits) == 5
    assert waits == sorted(set(waits))


def test_a_refused_download_asks_the_first_address_again_not_the_one_it_was_sent_to(
    flaky_host, mirror_host, monkeypatch, tmp_path
):
    # A release's link leads to a signed address that stops working; asking for the link
    # again is what gives a new one.
    signed_url, signed_answers, signed_requests = flaky_host
    signed_answers.append(403)
    link_url, link_answers, link_requests = mirror_host
    link_answers.extend([f"to:{signed_url}?signed=1", f"to:{signed_url}?signed=2"])
    # WHY: skip the real backoff waits; the retry decisions stay real.
    monkeypatch.setattr(pinned_download.time, "sleep", lambda _seconds: None)

    fetch_pinned_model(
        url=link_url,
        destination=tmp_path / "artifact",
        sha256=hashlib.sha256(_BODY).hexdigest(),
    )

    assert len(link_requests) == 2
    assert [path.split("?")[1] for path in signed_requests] == ["signed=1", "signed=2"]


def test_a_missing_file_fails_at_once(flaky_host, download):
    url, answers, requests = flaky_host
    fetch, destination = download
    answers.append(404)

    with pytest.raises(HTTPError):
        fetch(url)

    assert len(requests) == 1
    assert not destination.exists()


@pytest.fixture
def install_font(flaky_host, mirror_host, monkeypatch, tmp_path):
    """Install one font whose two sources are the loopback hosts; return its path and the waits."""
    waits: list[float] = []
    # WHY: the clock; these tests also check that a working mirror costs no wait.
    monkeypatch.setattr(pinned_download.time, "sleep", waits.append)
    font = script_fonts.ScriptFont("artifact", hashlib.sha256(_BODY).hexdigest(), len(_BODY))
    # WHY: one synthetic pin on two loopback sources; fetching and verification stay real.
    monkeypatch.setattr(script_fonts, "SCRIPT_FONTS", (font,))
    first, mirror = flaky_host[0], mirror_host[0]
    monkeypatch.setattr(script_fonts.ScriptFont, "url", property(lambda _self: first))
    monkeypatch.setattr(script_fonts.ScriptFont, "mirror_url", property(lambda _self: mirror))

    def install():
        script_fonts.install_script_fonts(tmp_path)
        return tmp_path / "artifact"

    return install, waits


@pytest.mark.parametrize("answer", [503, 429, "reset", "cut"])
def test_a_font_comes_from_the_mirror_at_once_when_its_host_is_busy(
    flaky_host, mirror_host, install_font, answer
):
    install, waits = install_font
    flaky_host[1].extend([answer] * 100)

    assert install().read_bytes() == _BODY
    assert (len(flaky_host[2]), len(mirror_host[2]), waits) == (1, 1, [])


def test_a_working_host_leaves_the_mirror_alone(mirror_host, install_font):
    install, _waits = install_font

    assert install().read_bytes() == _BODY
    assert mirror_host[2] == []


def test_a_mirror_without_the_file_does_not_stop_the_wait_for_the_host(
    flaky_host, mirror_host, install_font
):
    install, waits = install_font
    flaky_host[1].extend([503, 503])
    mirror_host[1].extend([403] * 100)

    assert install().read_bytes() == _BODY
    assert len(waits) == 2


def test_a_mirror_that_serves_other_bytes_is_refused(
    flaky_host, mirror_host, install_font, tmp_path
):
    install, _waits = install_font
    flaky_host[1].append(503)
    mirror_host[1].append("other")

    with pytest.raises(ValueError, match="is not the pinned"):
        install()

    assert not any(tmp_path.iterdir())


def test_a_file_missing_from_its_host_is_not_looked_for_on_the_mirror(
    flaky_host, mirror_host, install_font
):
    install, _waits = install_font
    flaky_host[1].append(404)

    with pytest.raises(HTTPError):
        install()

    assert mirror_host[2] == []
