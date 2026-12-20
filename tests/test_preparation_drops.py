"""A picture missing one demanded fact drops out of the film; the run goes on (#3189).

The line: a producer that answered and left one picture without its fact drops that
picture, named, with its reason. A producer that could not be reached, or could not run
at all, still fails the run: that is unfinished work the next run picks up.
"""

from __future__ import annotations

import io
from dataclasses import replace

from PIL import Image

from immich_memories.api.immich import ImmichAPIError
from immich_memories.tracking import timing
from tests.test_editorial_preparation import preview, run, successful_ports


def _tiny_preview() -> bytes:
    """A real picture too small to measure: it decodes, but owes no pixel facts."""
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), (10, 10, 10)).save(buffer, "JPEG")
    return buffer.getvalue()


def _serving(bad: dict[str, bytes]):
    return lambda asset_id: bad.get(asset_id, preview())


def _produced_for(calls, producer):
    return {asset_id for name, ids in calls if name == producer for asset_id in ids}


def test_a_preview_that_is_not_a_picture_drops_it_and_the_rest_prepare(tmp_path):
    calls = []

    result = run(
        tmp_path,
        ports=successful_ports(calls),
        fetch_preview=_serving({"aa1": b"<html>not a picture</html>"}),
    )

    assert result.complete
    assert "preview" in result.dropped_sources["aa1"]
    assert "bb2" not in result.dropped_sources
    assert not any(key.startswith("preview:") for key in result.failures)
    # Nothing is paid for a picture that already left.
    assert _produced_for(calls, "captions") == {"bb2"}


def test_a_picture_without_pixel_facts_drops_and_the_run_completes(tmp_path):
    result = run(
        tmp_path, ports=successful_ports([]), fetch_preview=_serving({"aa1": _tiny_preview()})
    )

    assert result.complete
    assert "pixel facts" in result.dropped_sources["aa1"]
    assert not any(key.startswith("pixel:") for key in result.failures)
    assert not result.missing_by_producer


def test_a_picture_the_heads_cannot_read_drops_and_the_run_completes(tmp_path):
    calls = []
    good = successful_ports(calls)

    def heads(**kwargs):
        # WHY: replaces the ONNX encoder; this is its answer for one unreadable preview.
        readable = [a for a in kwargs["asset_ids"] if a != "aa1"]
        good.heads(**(kwargs | {"asset_ids": readable}))
        return {"public_heads:aa1": "UnidentifiedImageError: cannot identify image file"}

    result = run(tmp_path, ports=replace(good, heads=heads), fetch_preview=lambda _: preview())

    assert result.complete
    assert "head" in result.dropped_sources["aa1"]
    assert "public_heads:aa1" not in result.failures
    assert not result.missing_by_producer


def test_a_picture_a_detector_cannot_read_drops_and_the_run_completes(tmp_path):
    calls = []
    good = successful_ports(calls)

    def detectors(**kwargs):
        # WHY: replaces the detector worker; it names the one preview it could not open.
        head = sorted(kwargs["pending"])[0]
        pending = {
            name: tuple(a for a in ids if not (name == head and a == "aa1"))
            for name, ids in kwargs["pending"].items()
        }
        good.detectors(**(kwargs | {"pending": pending}))
        return {f"{head}:aa1": "cannot identify image file"}

    result = run(
        tmp_path, ports=replace(good, detectors=detectors), fetch_preview=lambda _: preview()
    )

    assert result.complete
    assert "aa1" in result.dropped_sources
    assert not any(key.startswith("detector:") for key in result.failures)


def test_immich_unreachable_for_the_batch_still_fails_the_run(tmp_path):
    def unreachable(_asset_id):
        # WHY: Immich is the external boundary; past the client's retries a refused
        # connection arrives as a transport failure with no HTTP status.
        raise ImmichAPIError("Request failed: cannot reach immich:2283 (ConnectError)")

    result = run(tmp_path, ports=successful_ports([]), fetch_preview=unreachable)

    assert not result.complete
    assert not result.dropped_sources


def test_an_immich_server_error_still_fails_the_run(tmp_path):
    def broken(asset_id):
        if asset_id == "aa1":
            # WHY: Immich is the external boundary; a 5xx is unfinished work, not an answer.
            raise ImmichAPIError("Internal server error", status_code=500)
        return preview()

    result = run(tmp_path, ports=successful_ports([]), fetch_preview=broken)

    assert not result.complete
    assert not result.dropped_sources


def test_a_heads_producer_that_cannot_run_still_fails_the_run(tmp_path):
    def heads(**_kwargs):
        # WHY: replaces the ONNX encoder failing to load on this host.
        raise RuntimeError("encoder weights missing")

    result = run(
        tmp_path,
        ports=replace(successful_ports([]), heads=heads),
        fetch_preview=lambda _: preview(),
    )

    assert not result.complete
    assert not result.dropped_sources
    assert "encoder weights missing" in result.failures["public_heads"]


def test_a_caption_timeout_still_fails_the_run(tmp_path):
    good = successful_ports([])

    def captions(**kwargs):
        # WHY: replaces the caption server; it timed out on one picture.
        good.captions(**(kwargs | {"asset_ids": [a for a in kwargs["asset_ids"] if a != "aa1"]}))
        return {"aa1": "ReadTimeout: timed out"}

    result = run(
        tmp_path, ports=replace(good, captions=captions), fetch_preview=lambda _: preview()
    )

    assert not result.complete
    assert "aa1" not in result.dropped_sources
    assert result.failures["caption:aa1"] == "ReadTimeout: timed out"


def test_a_caption_service_that_is_down_still_fails_the_run(tmp_path):
    def captions(**_kwargs):
        # WHY: replaces the caption server refusing every connection.
        raise ConnectionError("connection refused")

    result = run(
        tmp_path,
        ports=replace(successful_ports([]), captions=captions),
        fetch_preview=lambda _: preview(),
    )

    assert not result.complete
    assert not result.dropped_sources
    assert "connection refused" in result.failures["captions"]


def test_the_drop_reason_lands_in_the_trace(tmp_path):
    with timing.collecting() as collected, timing.span("preparation") as measured:
        run(
            tmp_path,
            ports=successful_ports([]),
            fetch_preview=_serving({"aa1": b"not a picture"}),
        )

    assert any("1 pictures leave the film" in w and "preview" in w for w in measured.warnings)
    assert collected.diagnostics["dropped_sources"] == 1
    reasons = collected.diagnostics["dropped_reasons"]
    assert sum(reasons.values()) == 1
    assert any("preview" in reason for reason in reasons)
