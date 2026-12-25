"""`titles fonts --install` writes only files that hash to their pins."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from immich_memories.titles import script_fonts
from immich_memories.titles.script_fonts import (
    SCRIPT_FONTS,
    ScriptFont,
    install_script_fonts,
    installed_script_fonts,
)

_BODY = b"\x00\x01\x00\x00 a pinned face"
_PIN = ScriptFont("NotoSansHebrew-Bold.ttf", hashlib.sha256(_BODY).hexdigest(), len(_BODY))


class _FontHost:
    """A loopback font host: what it serves, and how often it was asked."""

    body = _BODY
    requests = 0


@pytest.fixture
def font_host(monkeypatch: pytest.MonkeyPatch) -> Iterator[_FontHost]:
    host = _FontHost()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 -- stdlib server interface
            host.requests += 1
            self.send_response(200)
            self.send_header("Content-Length", str(len(host.body)))
            self.end_headers()
            self.wfile.write(host.body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    # WHY: the real table is 43 MB of downloads; one pin on a loopback host exercises the
    # same loop.
    monkeypatch.setattr(script_fonts, "SCRIPT_FONTS", (_PIN,))
    url = f"http://127.0.0.1:{server.server_port}/{_PIN.file}"
    monkeypatch.setattr(ScriptFont, "url", property(lambda _self: url))
    monkeypatch.setattr(ScriptFont, "mirror_url", property(lambda _self: url))
    try:
        yield host
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.usefixtures("font_host")
def test_a_file_that_matches_its_pin_is_written(tmp_path: Path) -> None:
    written = install_script_fonts(tmp_path)

    assert written == ["NotoSansHebrew-Bold.ttf"]
    assert (tmp_path / "NotoSansHebrew-Bold.ttf").read_bytes() == _BODY


def test_a_file_that_does_not_match_is_refused_at_once(
    tmp_path: Path, font_host: _FontHost
) -> None:
    font_host.body = b"<html>a proxy error page"

    with pytest.raises(ValueError, match="NotoSansHebrew-Bold.ttf: digest .* is not the pinned"):
        install_script_fonts(tmp_path)

    assert font_host.requests == 1
    assert not any(tmp_path.iterdir())


def test_a_second_install_fetches_nothing(tmp_path: Path, font_host: _FontHost) -> None:
    install_script_fonts(tmp_path)

    assert install_script_fonts(tmp_path) == []
    assert font_host.requests == 1


@pytest.mark.usefixtures("font_host")
def test_the_renderer_finds_what_the_install_wrote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IMMICH_MEMORIES_FONTS_DIR", str(tmp_path))
    install_script_fonts()

    assert installed_script_fonts(bold=True) == (tmp_path / "NotoSansHebrew-Bold.ttf",)
    assert installed_script_fonts(bold=False) == ()


def test_every_pin_is_a_full_sha256_on_a_pinned_url() -> None:
    for font in SCRIPT_FONTS:
        assert len(font.sha256) == 64
        assert "/main/" not in font.url
        for url in (font.url, font.mirror_url):
            assert script_fonts.NOTO_COMMIT in url or script_fonts.NOTO_CJK_TAG in url


def test_the_mirror_names_the_same_file_of_the_same_commit() -> None:
    urls = {font.file: font.mirror_url for font in SCRIPT_FONTS}

    assert urls["NotoSansThai-Bold.ttf"] == (
        "https://cdn.jsdelivr.net/gh/notofonts/notofonts.github.io@"
        f"{script_fonts.NOTO_COMMIT}/fonts/NotoSansThai/unhinted/ttf/NotoSansThai-Bold.ttf"
    )
    assert urls["NotoSansCJK-Bold.ttc"] == (
        "https://cdn.jsdelivr.net/gh/notofonts/noto-cjk@Sans2.004/Sans/OTC/NotoSansCJK-Bold.ttc"
    )


def test_both_weights_of_every_script_are_pinned() -> None:
    regular = {font.file.replace("-Regular.", ".") for font in SCRIPT_FONTS if not font.bold}
    bold = {font.file.replace("-Bold.", ".") for font in SCRIPT_FONTS if font.bold}

    assert regular == bold
