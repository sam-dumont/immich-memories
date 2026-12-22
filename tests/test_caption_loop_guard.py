"""A caption answer stuck repeating itself is asked once more with a repetition guard.

The bundled caption server (llama.cpp) reads its repetition penalty as `repeat_penalty`;
the contract's `repetition_penalty` never reaches its sampler, so a picture of a pattern
can send the model into "1000000..." until the token cap. The second attempt names the
penalty the way that server reads it. Only after two failed answers is the picture
marked as one the model could not describe.
"""

from __future__ import annotations

import http.server
import io
import json
import threading

import pytest
from PIL import Image

from immich_memories.analysis.captions import requests as captions
from immich_memories.analysis.captions.contract import API_MODEL, REPETITION_PENALTY
from immich_memories.analysis.captions.outcomes import mark_states
from immich_memories.operations.cancellation import check_cancelled
from immich_memories.store.caption_provenance import CaptionOrigin
from tests.annotation_rows import annotation_store, count_rows, read_rows

_LOOP = '{"description": "A series of 1' + "0" * 300
_GOOD = json.dumps({"description": "Rows of printed digits on paper.", "setting": "a desk"})


def _preview() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (100, 80), (200, 200, 200)).save(out, "JPEG")
    return out.getvalue()


class _LoopingServer:
    """Loops until the token cap unless asked with llama.cpp's own penalty name."""

    def __init__(self, *, guard_helps: bool = True, first: str = _LOOP) -> None:
        self.bodies: list[dict] = []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler's name
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                server.bodies.append(body)
                guarded = "repeat_penalty" in body
                content = _GOOD if guarded and guard_helps else _LOOP
                if len(server.bodies) == 1:
                    content = first
                finish = "length" if content == _LOOP else "stop"
                reply = json.dumps(
                    {
                        "model": API_MODEL,
                        "choices": [{"finish_reason": finish, "message": {"content": content}}],
                        "usage": {"prompt_tokens": 300, "completion_tokens": 140},
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, *args: object) -> None:
                return

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/v1"

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


@pytest.fixture
def probed(monkeypatch):
    # WHY: the provider probe's control captions are their own contract, tested elsewhere.
    monkeypatch.setattr(
        captions,
        "check_provider",
        lambda base_url, *_, **__: CaptionOrigin(model_id=API_MODEL, endpoint=base_url),
    )


def _run(store, server):
    return captions.prepare_captions(
        store=store,
        base_url=server.base_url,
        asset_ids=("a",),
        preview_for=lambda _: _preview(),
        timeout=5,
        concurrency=1,
        check_cancelled=check_cancelled,
        progress=lambda *_: None,
    )


def test_a_looping_answer_is_asked_again_with_the_guard_and_captioned(probed):
    server = _LoopingServer()
    try:
        store = annotation_store()
        assert _run(store, server) == {}
    finally:
        server.close()
    first, second = server.bodies
    assert "repeat_penalty" not in first
    assert second["repeat_penalty"] == REPETITION_PENALTY
    assert {k: v for k, v in second.items() if k != "repeat_penalty"} == first
    assert [row["text"] for row in read_rows(store, "descriptions")] == [
        "Rows of printed digits on paper."
    ]
    assert count_rows(store, "description_unavailable") == 0


def test_a_loop_the_guard_cannot_break_is_marked_and_the_mark_reads_back(probed):
    server = _LoopingServer(guard_helps=False)
    try:
        store = annotation_store()
        assert _run(store, server) == {}
    finally:
        server.close()
    assert "repeat_penalty" in server.bodies[1]
    assert count_rows(store, "descriptions") == 0
    with store.connect() as connection:
        assert mark_states(connection, ("a",), lambda _: _preview()).verdicts == {"a"}


def test_an_answer_that_did_not_loop_is_asked_again_unchanged(probed):
    server = _LoopingServer(first="not JSON at all")
    try:
        assert _run(annotation_store(), server) == {}
    finally:
        server.close()
    first, second = server.bodies
    assert first == second


@pytest.mark.parametrize(
    ("content", "finish", "looped"),
    [
        (_LOOP, "length", True),
        ('{"description": "' + "ha" * 60, "length", True),
        ('{"description": "A long walk along the shore at dusk with the dog and', "length", False),
        (_LOOP, "stop", False),
    ],
    ids=["one digit", "two characters", "long but varied", "stopped on its own"],
)
def test_only_a_capped_answer_repeating_itself_counts_as_a_loop(content, finish, looped):
    assert captions.looped(finish, content) is looped
