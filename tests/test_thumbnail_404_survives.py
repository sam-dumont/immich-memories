"""A missing asset must cost one photo, not the whole run.

Found by the capability matrix: after 409 seconds of analysis a single
`GET /assets/<id>/thumbnail` returning 404 ended the generation. In a library
of tens of thousands of assets something is always mid-import or just deleted,
so this is routine rather than exceptional.

The photo call site already meant to be tolerant, but it caught
`(OSError, RuntimeError, ValueError)`, and Immich raises `ImmichNotFoundError`,
which inherits from `ImmichAPIError` and none of those.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from immich_memories.api.immich import ImmichNotFoundError
from immich_memories.api.models import Asset
from immich_memories.photos import photo_pipeline

_URL = httpx.Request("GET", "http://immich.invalid/api/assets/gone/original")
# What a lost file looks like: Immich's own error, and httpx's from a download, which streams.
_GONE = [
    ImmichNotFoundError("Resource not found", status_code=404),
    httpx.HTTPStatusError("404 Not Found", request=_URL, response=httpx.Response(404)),
]


@pytest.mark.parametrize("error", _GONE, ids=["immich", "httpx"])
@pytest.mark.parametrize("edited", [False, True], ids=["original", "edited"])
def test_rendering_skips_a_photo_whose_file_is_gone(
    tmp_path: Path, error: Exception, edited: bool
) -> None:
    """`render_single_photo` returns None for a skip; callers do `if clip:`."""
    asset = Asset(
        id="gone",
        type="IMAGE",
        fileCreatedAt="2026-01-05T00:00:00Z",
        fileModifiedAt="2026-01-05T00:00:00Z",
        updatedAt="2026-01-05T00:00:00Z",
        width=4032,
        height=3024,
        isEdited=edited,
    )
    asked: list[dict[str, bool]] = []

    def download(_asset_id: str, _path: Path, **which: bool) -> None:
        asked.append(which)
        raise error

    result = photo_pipeline.render_single_photo(
        asset, photo_pipeline.PhotoConfig(), 1920, 1080, tmp_path, download_fn=download
    )

    assert result is None
    assert asked == [{"edited": True} if edited else {}]
