"""A camera video comes back months later as a starred, silent SDR copy."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import ALL_PICTURES, Picture
from tests.integration.features import real_editor
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    assert_hdr,
    frames_of,
    record_hdr,
)

pytestmark = [pytest.mark.integration, pytest.mark.fake_immich_only("serves its own videos")]


def _received(path: Path, video: Path) -> None:
    """The chat app drops sound and HDR, compresses again and pads by one frame."""
    convert = (
        "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
        "tonemap=mobius,zscale=t=bt709:m=bt709:r=tv,format=yuv420p,"
        "tpad=stop_mode=clone:stop=1"
    )
    subprocess.run(  # noqa: S603
        [
            *("ffmpeg", "-v", "error", "-i", str(video), "-an", "-vf", convert),
            *("-c:v", "libx264", "-preset", "ultrafast", "-crf", "32", str(path)),
        ],
        check=True,
        timeout=120,
    )


def _picture(file: Path, taken_at: str) -> Picture:
    still = ALL_PICTURES[0]
    return replace(
        still,
        asset_id=file.stem,
        filename=file.name,
        kind="video",
        source_id=still.asset_id,
        taken_at=taken_at,
        source_file=str(file),
        width=1280,
        height=720,
        seconds=6,
        people=(),
        faces=(),
    )


@pytest.mark.feature("generate.copies-fold")
def test_a_film_shows_a_video_once_when_a_copy_came_back_months_later(tmp_path: Path):
    first, second = tmp_path / "IMG_4201.mp4", tmp_path / "IMG_4202.mp4"
    source = (
        "testsrc2=size=1280x720:rate=30:duration=6,"
        "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709,"
        "zscale=t=linear:npl=100,format=gbrpf32le,"
        "zscale=p=bt2020:t=arib-std-b67:m=bt2020nc:r=tv,format=yuv420p10le"
    )
    record_hdr(first, source)
    record_hdr(second, source + ",hue=s=0,negate")
    copy = tmp_path / "received.mp4"
    _received(copy, first)
    held = (
        _picture(first, "2024-02-10T10:00:00.000Z"),
        _picture(second, "2024-02-10T11:00:00.000Z"),
        replace(
            _picture(copy, "2024-06-20T18:00:00.000Z"),
            filename="a12f2c09-322d-4178-8dfa-d1a423901501.mp4",
            is_favorite=True,
            forwarded=True,
            seconds=6 + 1 / 30,
        ),
    )
    server = FakeImmichServer.start(tmp_path / "immich", held=held)
    try:
        home = real_editor.home_on(tmp_path / "home", server, HDR_OUTPUT)
        period = ("--start", "2024-02-01", "--end", "2024-06-30", "--duration", "30", "--no-music")
        made = real_editor.generate(home, *period, "--quiet")
        cached = real_editor.cut_of(home, *period)
    finally:
        server.close()

    assert {"IMG_4201", "received"} <= made.pool()
    for played in (made.carriers, cached["carriers"]):
        assert [row["asset_id"] for row in played] == ["IMG_4201", "IMG_4202"]
        assert played[0]["taken"].startswith("2024-02-10")
        assert played[0]["favourite"]
    assert_hdr(made.film, HLG)
    # Only the first recording has colour. Count the times it comes on screen.
    chroma = frames_of(made.film, rate=4)[..., 1:].astype(float)
    colour = np.abs(chroma - 512).mean(axis=(1, 2, 3)) > 60
    assert np.count_nonzero(np.diff(np.r_[False, colour].astype(int)) == 1) == 1
