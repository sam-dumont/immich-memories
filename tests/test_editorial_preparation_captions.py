"""Real caption orchestration with synthetic responses, including durable failures."""

import contextlib
import http.server
import io
import json
import threading
import time
from dataclasses import asdict

import pytest
from PIL import Image

from immich_memories.analysis.captions import requests as captions
from immich_memories.analysis.captions.contract import (
    API_MODEL,
    DESCRIPTION_MODEL,
    validate_envelope,
)
from immich_memories.analysis.captions.outcomes import MarkStates, digest, mark_states
from immich_memories.analysis.captions.wire import request_bytes, tile_preview
from immich_memories.analysis.llm.metrics import collecting
from immich_memories.analysis.llm.usage_record import USAGE_FILE, write_llm_usage
from immich_memories.operations.cancellation import (
    PipelineCancelled,
    cancellation_scope,
    check_cancelled,
)
from immich_memories.operations.caption_origins import caption_origin_summary
from immich_memories.store.caption_provenance import CaptionOrigin, origins_for
from tests.annotation_rows import annotation_store, count_rows, read_rows


def preview():
    out = io.BytesIO()
    Image.new("RGB", (100, 80), (110, 70, 30)).save(out, "JPEG")
    return out.getvalue()


def outcome(image, *, error="invalid:bad JSON", finish_reason="stop", envelope=None):
    raw = "not-json"
    return captions.CallOutcome(
        envelope=envelope,
        error=error,
        elapsed_seconds=0.1,
        finish_reason=finish_reason,
        completion_tokens=4,
        prompt_tokens=30,
        raw_sha256=digest(raw.encode()),
        raw_content=raw,
        request_sha256=digest(request_bytes(image)),
        image_sha256=digest(image),
    )


def _probed():
    """What an accepted probe hands back, for tests that replace the probe itself."""
    return CaptionOrigin(model_id=API_MODEL, endpoint="http://localhost:8092/v1")


def run(store, **kwargs):
    return captions.prepare_captions(
        store=store,
        timeout=5,
        concurrency=2,
        check_cancelled=check_cancelled,
        progress=lambda *_: None,
        **{
            "base_url": "http://localhost:8092/v1",
            "asset_ids": ("a",),
            "preview_for": lambda _: preview(),
            **kwargs,
        },
    )


def test_two_actual_invalid_completions_become_bound_unavailable(monkeypatch):
    calls = []
    monkeypatch.setattr(captions, "check_provider", lambda *_, **__: _probed())

    def ask(_url, image, **_kwargs):
        calls.append(image)
        return outcome(image)

    monkeypatch.setattr(captions, "_ask_one", ask)
    store = annotation_store()
    assert run(store) == {}
    assert len(calls) == 2
    with store.connect() as connection:
        found = mark_states(connection, ("a",), lambda _: preview())
    assert found.verdicts == {"a"}
    assert count_rows(store, "descriptions") == 0


def test_rounds_check_the_provider_once_until_a_request_fails(monkeypatch):
    checks = []
    monkeypatch.setattr(captions, "check_provider", lambda *_, **__: checks.append(1) or _probed())
    envelope = validate_envelope({"description": "People sit together.", "setting": "a room"})
    healthy = [True]

    def ask(_url, image, **_):
        if healthy[0]:
            return outcome(image, envelope=envelope, error=None)
        return outcome(image, error="TimeoutError", finish_reason=None)

    monkeypatch.setattr(captions, "_ask_one", ask)
    store = annotation_store()

    assert run(store, asset_ids=("a",)) == {}
    assert run(store, asset_ids=("b",)) == {}
    assert len(checks) == 1

    healthy[0] = False
    assert run(store, asset_ids=("c",)) == {"c": "TimeoutError"}
    healthy[0] = True
    assert run(store, asset_ids=("d",)) == {}
    assert len(checks) == 2


def test_transport_failures_never_fabricate_terminal_unavailable(monkeypatch):
    monkeypatch.setattr(captions, "check_provider", lambda *_, **__: _probed())
    monkeypatch.setattr(
        captions,
        "_ask_one",
        lambda _url, image, **_: outcome(image, error="TimeoutError", finish_reason=None),
    )
    store = annotation_store()
    assert run(store) == {"a": "TimeoutError"}
    with store.connect() as connection:
        assert mark_states(connection, ("a",), lambda _: preview()) == MarkStates()


def test_success_uses_exact_wire_and_writes_only_description_and_setting(monkeypatch):
    monkeypatch.setattr(captions, "check_provider", lambda *_, **__: _probed())
    envelope = validate_envelope({"description": "People sit together.", "setting": "a room"})

    def ask(_url, image, **_):
        assert image == tile_preview(preview())
        return outcome(image, envelope=envelope, error=None)

    monkeypatch.setattr(captions, "_ask_one", ask)
    store = annotation_store()
    assert run(store) == {}
    (row,) = read_rows(store, "descriptions")
    assert (row["model"], row["text"]) == (DESCRIPTION_MODEL, "People sit together.")
    fields = read_rows(store, "description_fields")
    assert [(row["field"], row["value"]) for row in fields] == [("setting", "a room")]


def test_thread_worker_inherits_cancellation_context_and_does_not_retry(monkeypatch):
    monkeypatch.setattr(captions, "check_provider", lambda *_, **__: _probed())
    requested = []

    def ask(_url, image, **_):
        requested.append(image)
        return outcome(image)

    monkeypatch.setattr(captions, "_ask_one", ask)

    def check():
        if requested:
            raise PipelineCancelled()

    store = annotation_store()
    with pytest.raises(PipelineCancelled), cancellation_scope(check):
        run(store)
    assert len(requested) == 1


def test_actual_call_outcome_keys_match_durable_failure_contract():
    row = asdict(outcome(tile_preview(preview())))
    assert len(row) == 10


def test_controls_and_worker_captions_reach_attempt_and_run_totals(open_endpoint):
    store = annotation_store()
    with collecting() as run_usage, collecting() as attempt_usage:
        assert run(store, base_url=open_endpoint.base_url) == {}

    for usage in (attempt_usage, run_usage):
        assert usage.calls == 4
        assert usage.prompt_tokens == 4 * 310
        assert usage.completion_tokens == 4 * 22


def test_usage_report_separates_controls_from_captions(tmp_path, open_endpoint):
    store = annotation_store()
    with collecting() as usage:
        assert run(store, base_url=open_endpoint.base_url) == {}
    write_llm_usage(tmp_path, usage)

    report = json.loads((tmp_path / USAGE_FILE).read_text())
    assert report["by_stage"]["caption_controls"]["calls"] == 3
    assert report["by_stage"]["caption"]["calls"] == 1
    assert report["by_model"]["served-caption-revision"]["calls"] == 4


def test_invalid_reply_is_counted_and_missing_usage_is_not_reported_as_free(tmp_path):
    reply = {
        "model": "served-caption-revision",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {
                    "content": json.dumps(
                        {"description": "Two people walk a dog.", "setting": "a park"}
                    )
                },
            }
        ],
        "usage": {"prompt_tokens": 310, "completion_tokens": 22},
    }
    invalid = {**reply, "choices": [{"finish_reason": "stop", "message": {"content": "bad JSON"}}]}
    server = _CaptionServer(None, replies=[reply] * 3 + [invalid, {**reply, "usage": None}])
    try:
        store = annotation_store()
        with collecting() as usage:
            assert run(store, base_url=server.base_url) == {}
        write_llm_usage(tmp_path, usage)
    finally:
        server.close()

    report = json.loads((tmp_path / USAGE_FILE).read_text())
    assert report["calls"] == 5
    assert report["prompt_tokens"] == 4 * 310
    assert report["completion_tokens"] == 4 * 22
    assert report["unmetered_calls"] == 1
    assert report["usage_complete"] is False
    assert report["by_stage"]["caption"]["calls"] == 2
    assert report["by_stage"]["caption"]["unmetered_calls"] == 1


class _CaptionServer:
    """A caption endpoint, optionally gated on a bearer token, that records what it was sent."""

    def __init__(
        self,
        token: str | None,
        *,
        open_probe: bool = False,
        served: dict | None = None,
        answer: dict | None = None,
        replies: list[dict] | None = None,
        first_completion_delay: float = 0.0,
    ) -> None:
        self.seen_authorization: list[str | None] = []
        inventory = json.dumps(
            {"data": [{"id": API_MODEL} | (served or {"owned_by": "served-revision"})]}
        ).encode()
        completion = json.dumps(
            {
                "model": "served-caption-revision",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                answer
                                or {"description": "Two people walk a dog.", "setting": "a park"}
                            )
                        },
                    }
                ],
                "usage": {"completion_tokens": 22, "prompt_tokens": 310},
            }
        ).encode()
        completions = [json.dumps(reply).encode() for reply in replies] if replies else [completion]
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self, body: bytes) -> None:
                server.seen_authorization.append(self.headers.get("Authorization"))
                if token is not None and self.headers.get("Authorization") != f"Bearer {token}":
                    server.unauthorized += 1
                    self.send_error(401, "Unauthorized")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802 — BaseHTTPRequestHandler's name
                if open_probe:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(inventory)))
                    self.end_headers()
                    self.wfile.write(inventory)
                    return
                self._answer(inventory)

            def do_POST(self) -> None:  # noqa: N802 — BaseHTTPRequestHandler's name
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if server.completions_seen == 0:
                    time.sleep(first_completion_delay)
                server.completions_seen += 1
                self._answer(completions.pop(0) if len(completions) > 1 else completions[0])

            def log_message(self, *args: object) -> None:
                return

        self.unauthorized = 0
        self.completions_seen = 0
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
def token_gated_endpoint():
    server = _CaptionServer("caption-token")
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def open_endpoint():
    server = _CaptionServer(None)
    try:
        yield server
    finally:
        server.close()


def test_configured_key_authorizes_the_probe_and_the_completion(token_gated_endpoint):
    store = annotation_store()
    failures = run(
        store,
        base_url=token_gated_endpoint.base_url,
        api_key="caption-token",
    )

    assert failures == {}
    assert token_gated_endpoint.unauthorized == 0
    (row,) = read_rows(store, "descriptions")
    assert row["text"] == "Two people walk a dog."


def test_no_configured_key_leaves_the_request_headers_untouched(open_endpoint):
    store = annotation_store()
    failures = run(store, base_url=open_endpoint.base_url)

    assert failures == {}
    assert count_rows(store, "descriptions") == 1
    assert set(open_endpoint.seen_authorization) == {None}


def test_each_caption_keeps_what_the_endpoint_said_about_its_weights(open_endpoint):
    store = annotation_store()
    assert (
        run(
            store,
            base_url=open_endpoint.base_url,
            artifact_id="SmolVLM2-Q8_0@revision-one",
        )
        == {}
    )
    origin = origins_for(store, ("a",), DESCRIPTION_MODEL)["origins"][0]

    assert origin["model_id"] == API_MODEL
    assert origin["endpoint"] == open_endpoint.base_url
    assert origin["artifact_id"] == "SmolVLM2-Q8_0@revision-one"
    assert origin["served"] == {"owned_by": "served-revision"}
    assert len(origin["control_digest"]) == 16
    assert "caption-token" not in json.dumps(origin)


def test_two_captioners_behind_one_alias_leave_two_origins_in_the_bank():
    """The failure #933 names: one bank, two builds, nothing marking the seam.

    Both servers advertise the required alias, so neither the model id nor the
    URL can separate them; what separates them is what they answered.
    """
    mlx = _CaptionServer(
        None,
        served={"owned_by": "user"},
        answer={"description": "Two people walk a dog.", "setting": "a park"},
    )
    gguf = _CaptionServer(
        None,
        served={
            "aliases": [API_MODEL],
            "owned_by": "llamacpp",
            "meta": {"ftype": "Q8_0", "n_params": 409252800},
        },
        answer={"description": "A dog crosses grass.", "setting": "an open field"},
    )
    try:
        store = annotation_store()
        assert run(store, asset_ids=("a",), base_url=mlx.base_url) == {}
        assert run(store, asset_ids=("b",), base_url=gguf.base_url) == {}
        grouped = origins_for(store, ("a", "b"), DESCRIPTION_MODEL)
    finally:
        mlx.close()
        gguf.close()

    first, second = grouped["origins"]
    assert [first["assets"], second["assets"]] == [1, 1]
    assert first["served"] != second["served"]
    assert first["control_digest"] != second["control_digest"]
    # One asset is on the leading origin and goes unnamed; the other must be named.
    ((named, index),) = grouped["by_asset"].items()
    assert index == 1
    assert named in {"a", "b"}
    summary = caption_origin_summary(grouped)
    assert "2 distinct over 2 captions MIXED" in summary
    assert f"aliases={API_MODEL}, meta.ftype=Q8_0" in summary
    assert "meta.n_params=409252800, owned_by=llamacpp" in summary
    assert "owned_by=user" in summary


def test_the_same_server_probed_twice_is_the_same_origin(open_endpoint):
    """Origins are only a mixed-bank signal while one server keeps answering as one."""
    probe = (open_endpoint.base_url, 5, check_cancelled)
    first, second = captions.check_provider(*probe), captions.check_provider(*probe)

    assert first == second
    assert len({first, second}) == 1


def test_a_cold_endpoint_that_misses_the_first_control_is_given_a_second_try(caplog):
    """A just-started captioner answers its first request far too slowly, then runs fine."""
    server = _CaptionServer(None, first_completion_delay=1.2)
    try:
        with caplog.at_level("INFO"):
            origin = captions.check_provider(server.base_url, 0.4, check_cancelled)
    finally:
        server.close()

    assert origin.endpoint == server.base_url
    assert "warming up" in caplog.text


def test_an_endpoint_advertising_another_model_is_refused():
    server = _CaptionServer(None, served={"id": "some-other-captioner"})
    try:
        store = annotation_store()
        with pytest.raises(ValueError) as refused:
            run(store, base_url=server.base_url)
    finally:
        server.close()

    assert API_MODEL in str(refused.value)


def test_a_run_with_no_pictures_at_all_groups_nothing():
    store = annotation_store()
    assert origins_for(store, (), DESCRIPTION_MODEL) == {}


def test_one_captioner_over_two_pictures_is_one_origin_and_names_no_asset(open_endpoint):
    store = annotation_store()
    assert run(store, asset_ids=("a", "b"), base_url=open_endpoint.base_url) == {}
    grouped = origins_for(store, ("a", "b"), DESCRIPTION_MODEL)

    assert grouped["by_asset"] == {}
    assert [origin["assets"] for origin in grouped["origins"]] == [2]
    assert "1 distinct over 2 captions [" in caption_origin_summary(grouped)


def test_a_refused_probe_names_the_setting_that_carries_the_token(token_gated_endpoint):
    store = annotation_store()
    with pytest.raises(PermissionError) as refused:
        run(store, base_url=token_gated_endpoint.base_url)

    assert "401" in str(refused.value)
    assert "caption_api_key" in str(refused.value)


def test_a_gate_on_completions_alone_still_names_the_setting():
    """Plenty of gateways leave `/models` open and charge for inference."""
    server = _CaptionServer("caption-token", open_probe=True)
    try:
        store = annotation_store()
        with pytest.raises(PermissionError) as refused:
            run(store, base_url=server.base_url)
    finally:
        server.close()

    assert "401" in str(refused.value)
    assert "caption_api_key" in str(refused.value)


class _Redirector:
    """Answers every request with a redirect to the same path on another host."""

    def __init__(self, target_base: str) -> None:
        class Handler(http.server.BaseHTTPRequestHandler):
            def _redirect(self) -> None:
                self.send_response(302)
                self.send_header("Location", target_base + self.path.removeprefix("/v1"))
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = _redirect  # noqa: N815 — BaseHTTPRequestHandler's name
            do_POST = _redirect  # noqa: N815 — BaseHTTPRequestHandler's name

            def log_message(self, *args: object) -> None:
                return

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        self.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}/v1"

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def test_the_caption_key_does_not_follow_a_redirect_to_another_host(open_endpoint):
    """#1212: a caption server that redirects must not hand our token to the next host."""
    other_host = open_endpoint.base_url.replace("127.0.0.1", "localhost")
    redirector = _Redirector(other_host)
    try:
        store = annotation_store()
        # The completion POST comes back as a GET that answers the inventory,
        # which fails the schema control; only the headers matter here.
        with contextlib.suppress(ValueError):
            run(store, base_url=redirector.base_url, api_key="caption-token")
    finally:
        redirector.close()

    assert open_endpoint.seen_authorization, "the redirect was never followed"
    assert set(open_endpoint.seen_authorization) == {None}


def test_a_caption_banked_without_an_origin_still_names_its_caption_contract():
    from immich_memories.analysis.captions.contract import (
        DESCRIPTION_SOURCE,
        DescriptionEnvelope,
    )
    from immich_memories.analysis.captions.requests import _remember_captions

    store = annotation_store()
    # The bank of an earlier build: the row exists, the origin was never recorded.
    _remember_captions(store, {"a": DescriptionEnvelope(description="A beach.", setting="beach")})

    grouped = origins_for(store, ("a",), DESCRIPTION_MODEL)

    summary = caption_origin_summary(grouped)
    assert f"{DESCRIPTION_MODEL} / {DESCRIPTION_SOURCE}" in summary
    assert "banked before origins were recorded" in summary


def test_a_worker_busy_with_another_gpu_phase_is_not_a_wrong_caption_url(monkeypatch):
    from immich_memories.analysis.captions import worker_wait

    """The run's own provider check reads the same 503 the preflight does (#2678)."""
    import urllib.error

    from immich_memories.analysis.captions.requests import CaptionServerBusy, _model_inventory

    busy = urllib.error.HTTPError(
        "http://worker.test/v1/models",
        503,
        "Service Unavailable",
        {},  # type: ignore[arg-type]  # WHY: HTTPError only reads headers lazily
        io.BytesIO(b'{"detail": "GPU is busy with another phase"}'),
    )
    # WHY: the network edge; a real worker answers this while a render holds the GPU.
    monkeypatch.setattr(
        "immich_memories.analysis.captions.requests.open_caption_url",
        lambda *_a, **_k: (_ for _ in ()).throw(busy),
    )
    # WHY: the wait is minutes long; virtual time runs it out at once.
    now = [0.0]
    monkeypatch.setattr(worker_wait, "_clock", lambda: now[0])
    monkeypatch.setattr(worker_wait, "_sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))

    with pytest.raises(CaptionServerBusy, match="stayed busy"):
        _model_inventory("http://worker.test/v1", timeout=1, api_key="")


def _other_preview():
    out = io.BytesIO()
    Image.new("RGB", (100, 80), (20, 90, 160)).save(out, "JPEG")
    return out.getvalue()


def _mark_on_an_older_preview(monkeypatch, store):
    """A picture marked unavailable on a preview Immich has since replaced (#3177)."""
    monkeypatch.setattr(captions, "check_provider", lambda *_, **__: _probed())
    # WHY: the caption model boundary; two capped completions make the mark.
    monkeypatch.setattr(
        captions, "_ask_one", lambda _url, image, **_: outcome(image, finish_reason="length")
    )
    assert run(store, preview_for=lambda _: _other_preview()) == {}
    with store.connect() as connection:
        assert mark_states(connection, ("a",), lambda _: _other_preview()).verdicts == {"a"}


def test_a_recaption_over_a_stale_mark_replaces_it_with_the_caption(monkeypatch):
    store = annotation_store()
    _mark_on_an_older_preview(monkeypatch, store)
    envelope = validate_envelope({"description": "People sit together.", "setting": "a room"})
    # WHY: the caption model boundary; the new preview captions fine.
    monkeypatch.setattr(
        captions, "_ask_one", lambda _url, image, **_: outcome(image, envelope=envelope, error=None)
    )
    assert run(store) == {}
    assert count_rows(store, "description_unavailable") == 0
    assert [row["text"] for row in read_rows(store, "descriptions")] == ["People sit together."]


def test_a_stale_mark_whose_recaption_fails_again_gets_a_fresh_mark(monkeypatch):
    store = annotation_store()
    _mark_on_an_older_preview(monkeypatch, store)
    assert run(store) == {}
    assert count_rows(store, "description_unavailable") == 1
    with store.connect() as connection:
        assert mark_states(connection, ("a",), lambda _: preview()).verdicts == {"a"}
    assert read_rows(store, "description_unavailable")[0]["preview_sha256"] == digest(preview())
