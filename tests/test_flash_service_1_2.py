"""A film made by this app against a Flash service still on 1.2.0.

`test_flash_service_http.py` has the other way round: a 1.2.0 app against this service.
"""

from __future__ import annotations

import io
import json
import logging
import threading
import wave
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from immich_memories.audio.generators import flash_api_backend
from immich_memories.audio.generators.flash_api_backend import FlashApiBackend, FlashApiConfig
from immich_memories.audio.music_pipeline import MusicPipeline
from immich_memories.audio.score_shape import FilmShape
from tests.test_music_one_piece import _photo_film

# What 1.2.0 answers, as it writes it.
HEALTH = '{"status": "ok", "busy": false, "engine": "ACE Music V1 Flash", "any_length": true}'
STARTED = '{"id": "take-1", "state": "running", "elapsed_seconds": 0.0}'
DONE = (
    '{"id": "take-1", "state": "done", "elapsed_seconds": 41.3, "result": {"seconds": 60.0, '
    '"bpm": 77, "planned_bpm": 76.8, "planned_caption": "a warm piano"}}'
)
# Every field 1.2.0 knows. It drops any other without a word.
FIELDS = {
    "caption",
    "keyscale",
    "timesignature",
    "duration",
    "seed",
    "bpm_band",
    "mood",
    "style",
}


def _wav(seconds: int) -> bytes:
    held = io.BytesIO()
    with wave.open(held, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\x10\x20" * 8000 * seconds)
    return held.getvalue()


@pytest.fixture
def service_1_2() -> Iterator[tuple[str, list[dict]]]:
    """Its address, and the bodies it was asked with."""
    asked: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def _answer(self, status: int, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            answers = {
                "/health": HEALTH.encode(),
                "/v1/takes/take-1": DONE.encode(),
                "/v1/takes/take-1/audio": _wav(60),
            }
            self._answer(200 if self.path in answers else 404, answers.get(self.path, b"{}"))

        def do_POST(self) -> None:
            asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self._answer(202, STARTED.encode())

        def do_DELETE(self) -> None:
            self._answer(200, b"{}")

        def log_message(self, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", asked
    server.shutdown()
    server.server_close()


async def test_a_film_gets_its_flash_song_from_a_1_2_service(
    service_1_2, tmp_path, monkeypatch, caplog
):
    monkeypatch.setattr(flash_api_backend, "POLL_SECONDS", 0.02)
    url, asked = service_1_2

    with caplog.at_level(logging.WARNING):
        async with MusicPipeline(generators=[FlashApiBackend(FlashApiConfig(url))]) as pipeline:
            made = await pipeline.generate_music_for_video(
                timeline=_photo_film(10, film_seconds=50.0),
                output_dir=tmp_path,
                num_versions=1,
                film_shape=FilmShape(film_seconds=50.0, moment_seconds=30.0),
            )

    song = made.versions[0]
    assert song.full_mix.is_file() and song.cuts_follow
    [body] = asked
    assert body.keys() == FIELDS
    assert "the song isn't shaped to the film" in caplog.text
