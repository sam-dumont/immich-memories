"""Which failures of a real preparation pass are the picture's own, and which are not."""

from __future__ import annotations

import httpx
import pytest

from immich_memories.analysis.preparation.acquire import PreparationResult
from immich_memories.analysis.preparation.unreadable import unreadable_pictures
from immich_memories.config.models.editorial_preparation import EditorialPreparationConfig
from tests.test_editorial_preparation import asset, preview, run, successful_ports


def _http(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "http://immich.test")
    return httpx.HTTPStatusError(
        str(status), request=request, response=httpx.Response(status, request=request)
    )


def _live_photo():
    return asset("bb2").model_copy(update={"live_photo_video_id": "cc3"})


def _raise_or(answer):
    if isinstance(answer, Exception):
        raise answer
    return answer


def _pass(tmp_path, *, previews=None, playback=(b"", 0)):
    """One pass over a still and a Live Photo; `previews` maps an id to its preview or error."""
    answers = previews or {}
    assets = [asset("aa1"), _live_photo()]
    result = run(
        tmp_path,
        assets=assets,
        ports=successful_ports([]),
        preparation_config=EditorialPreparationConfig(tier="no_captions"),
        # WHY: the Immich thumbnail and playback endpoints.
        fetch_preview=lambda asset_id: _raise_or(answers.get(asset_id, preview())),
        read_playback=lambda *_: _raise_or(playback),
    )
    return unreadable_pictures(result, assets)


@pytest.mark.parametrize("answer", [_http(404), b"not a picture"], ids=["404", "undecodable"])
def test_a_picture_without_a_usable_preview_cannot_be_read(tmp_path, answer):
    assert _pass(tmp_path, previews={"aa1": answer}) == {"aa1"}


@pytest.mark.parametrize(
    "answer", [_http(503), _http(401), httpx.ReadTimeout("x")], ids=["503", "401", "timeout"]
)
def test_a_preview_immich_failed_to_answer_is_unfinished_work(tmp_path, answer):
    assert _pass(tmp_path, previews={"aa1": answer}) == set()


@pytest.mark.parametrize(
    "playback",
    [_http(404), (b"\0\0\0\x08free", 8), (b"\0\0\0\x0cmoov\0\0\0\0", 12)],
    ids=["404", "no index", "damaged index"],
)
def test_a_live_photo_whose_clip_is_gone_or_damaged_cannot_be_read(tmp_path, playback):
    assert _pass(tmp_path, previews={"cc3": _http(404)}, playback=playback) == {"bb2"}


@pytest.mark.parametrize(
    "playback", [_http(503), _http(401), httpx.ReadTimeout("x")], ids=["503", "401", "timeout"]
)
def test_a_clip_without_a_preview_whose_playback_failed_is_unfinished_work(tmp_path, playback):
    assert _pass(tmp_path, previews={"cc3": _http(404)}, playback=playback) == set()


def test_a_model_service_failure_about_a_picture_is_unfinished_work():
    result = PreparationResult(
        requested=1,
        missing_by_producer={},
        failures={"caption:aa1": "ReadTimeout: "},
    )

    assert unreadable_pictures(result, [asset("aa1")]) == set()
