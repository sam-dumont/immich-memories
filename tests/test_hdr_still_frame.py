"""A still from an HDR video is tone-mapped like the film, not decoded raw (#3024)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageStat

from immich_memories.processing.frame_sampling import extract_frame_at
from immich_memories.processing.hdr_utilities import (
    check_zscale_available,
    detect_hdr_type,
    get_hdr_conversion_filter,
    still_sdr_filter,
)

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or not check_zscale_available(),
    reason="needs ffmpeg with zscale",
)

_TAGS = "setparams=colorspace=bt2020nc:color_primaries=bt2020:color_trc={}"
_SOURCE = "gradients=size=320x180:rate=10:duration=1:c0=0x5a7a4a:c1=0x806040:seed=1"


def _clip(path: Path, transfer: str | None) -> Path:
    if transfer:
        vf = "format=yuv420p10le," + _TAGS.format(transfer)
        codec = ["-c:v", "libx265", "-x265-params", "log-level=error"]
    else:
        vf, codec = "format=yuv420p", ["-c:v", "libx264"]
    subprocess.run(  # noqa: S603 - fixed argv
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", _SOURCE, "-vf", vf, *codec, str(path)],
        check=True,
    )
    return path


def _stats(jpg: Path) -> tuple[float, float]:
    with Image.open(jpg) as image:
        luma = ImageStat.Stat(image.convert("L")).mean[0]
        saturation = ImageStat.Stat(image.convert("HSV").getchannel("S")).mean[0]
    return luma, saturation


def _reference(video: Path, out: Path) -> Path:
    """The film's own filter applied by hand: what a tone-mapped still must look like."""
    chain = get_hdr_conversion_filter(detect_hdr_type(video), "sdr").lstrip(",")
    subprocess.run(  # noqa: S603 - fixed argv
        ["ffmpeg", "-v", "error", "-y", "-ss", "0.5", "-i", str(video), "-frames:v", "1"]
        + ["-q:v", "2", "-vf", chain, str(out)],
        check=True,
    )
    return out


@pytest.mark.parametrize("transfer", ["arib-std-b67", "smpte2084"])
def test_a_still_from_an_hdr_video_is_tone_mapped_not_raw(tmp_path, transfer):
    video = _clip(tmp_path / "hdr.mp4", transfer)
    assert still_sdr_filter(video)

    raw = extract_frame_at(video, timestamp=0.5, width=320, output_path=tmp_path / "raw.jpg")
    mapped = extract_frame_at(
        video,
        timestamp=0.5,
        width=320,
        output_path=tmp_path / "mapped.jpg",
        video_filter=still_sdr_filter(video),
    )
    reference = _reference(video, tmp_path / "ref.jpg")

    (raw_l, raw_s), (map_l, map_s), (ref_l, ref_s) = map(_stats, (raw, mapped, reference))
    print(
        f"{transfer}: raw L={raw_l:.1f} S={raw_s:.1f}; still L={map_l:.1f} S={map_s:.1f}; ref L={ref_l:.1f} S={ref_s:.1f}"
    )
    assert abs(map_l - ref_l) < 3 and abs(map_s - ref_s) < 5
    assert abs(raw_l - ref_l) > 8 or abs(raw_s - ref_s) > 15


def test_a_still_from_an_sdr_video_is_unchanged(tmp_path):
    video = _clip(tmp_path / "sdr.mp4", None)
    assert still_sdr_filter(video) == ""

    plain = extract_frame_at(video, timestamp=0.5, width=320, output_path=tmp_path / "a.jpg")
    filtered = extract_frame_at(
        video,
        timestamp=0.5,
        width=320,
        output_path=tmp_path / "b.jpg",
        video_filter=still_sdr_filter(video),
    )
    assert plain.read_bytes() == filtered.read_bytes()
