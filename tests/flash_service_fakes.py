"""A real Flash service over loopback HTTP with a stub in place of the Flash worker."""

from __future__ import annotations

import threading
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from immich_memories.audio.generators.flash_service import FlashService, Take, make_server


class StubWorker:
    """Writes a real WAV of the asked length once released; records what it was asked."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.release.set()
        self.seen: list[Take] = []
        self.fail_with: str | None = None
        self.abc = ""

    def __call__(self, take: Take, output: Path) -> dict:
        self.seen.append(take)
        self.release.wait(10)
        if self.fail_with:
            from immich_memories.audio.generators.base import GenerationFailure

            raise GenerationFailure("worker", reason=self.fail_with)
        if take.score_only:
            return {"abc": self.abc, "bpm": 80, "planned_bpm": 90.0}
        with wave.open(str(output), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(b"\0\0" * int(8000 * take.duration))
        return {
            "audio_path": str(output),
            "seconds": take.duration,
            "bpm": 80,
            "planned_bpm": 90.0,
            "planned_caption": "a piano",
            "abc": take.score or self.abc,
        }


@contextmanager
def serving(service: FlashService) -> Iterator[str]:
    """Serve `service` on a free loopback port; yields its base URL."""
    server = make_server(service, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
