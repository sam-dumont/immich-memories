"""Privacy mode hides as much of a large video as of a photo, measured in encoded films.

Every source holds the same waves once it is shown in the film: 130 film pixels long, so the
blur leaves part of them and a weaker or stronger blur shows. The blur's strength used to be
counted in source pixels, so a 4K video in a small film came out nearly readable, and a
small one was blurred past what a photo gets.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.title_background_renderer import TitleBackgroundRenderer
from immich_memories.processing.video_assembler import VideoAssembler
from tests.integration.conftest import requires_ffmpeg
from tests.integration.privacy_waves import (
    DRAWN,
    GREY,
    READABLE_WAVES,
    fitted,
    left_of_waves,
    middle,
    waves,
)

pytestmark = [pytest.mark.integration, requires_ffmpeg]

LANDSCAPE, PORTRAIT, SQUARE = (1280, 720), (720, 1280), (720, 720)
# Gone under the right blur, plain to see under the one a 4K source used to get.
FINE_WAVES = 48
HLG = "setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc"


def _hlg_plan() -> EncodingPlan:
    return EncodingPlan(
        codec=OutputCodec.H265,
        encoder="libx265",
        encoder_args=("-preset", "ultrafast", "-crf", "20"),
        target_transfer=HdrTransfer.HLG,
        tone_map_to_sdr=False,
        pixel_format="yuv420p10le",
        container="mp4",
    )


def _wave_clip(
    path: Path, size: tuple[int, int], film: tuple[int, int], *, length: int = READABLE_WAVES,
    hdr: bool = False, turned: bool = False,
) -> Path:  # fmt: skip
    """A short grey clip whose waves are `length` film pixels long once it fits the film."""
    width, height = size
    shown = fitted((height, width) if turned else size, film)
    per_pixel = max(shown) / max(size)
    depth, kind = (4, "<u2") if hdr else (1, "u1")
    luma = (waves(size, per_pixel, length) * depth).round().astype(kind)
    chroma = np.full(width * height // 2, 128 * depth, kind)
    frame = luma.tobytes() + chroma.tobytes()
    codec = ("libx265", "-x265-params", "log-level=error", "-vf", HLG) if hdr else ("libx264",)
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "rawvideo", "-pix_fmt", "yuv420p10le" if hdr else "yuv420p",
            "-s", f"{width}x{height}", "-r", "30", "-i", "pipe:0",
            "-c:v", *codec, "-preset", "ultrafast", "-crf", "14", str(path),
        ],
        input=frame * 6, check=True, capture_output=True,
    )  # fmt: skip
    return path


def _settings(film: tuple[int, int], *, fill: str, hdr: bool) -> AssemblySettings:
    return AssemblySettings(
        encoding_plan=_hlg_plan() if hdr else standalone_assembly_encoding_plan(14),
        target_resolution=film,
        transition=TransitionType.CUT,
        privacy_mode=True,
        scale_mode=fill,
    )


def _grey(film: Path, size: tuple[int, int]) -> np.ndarray:
    """The film's first frame, in 8-bit luma levels."""
    raw = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-i", str(film),
            "-frames:v", "1", "-pix_fmt", "yuv420p10le", "-f", "rawvideo", "pipe:1",
        ],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    luma = np.frombuffer(raw, "<u2")[: size[0] * size[1]]
    return luma.reshape(size[1], size[0]).astype(float) / 4


def _assembled(clip: AssemblyClip, count: int, settings: AssemblySettings, into: Path) -> Path:
    """One clip goes through the single-clip encoder, two through the streaming one."""
    return VideoAssembler(settings).assemble([clip] * count, into / "film.mp4")


@pytest.fixture(scope="module")
def photo_share(tmp_path_factory) -> float:
    """What the blur leaves of a photo, which is already at the film's size when blurred."""
    root = tmp_path_factory.mktemp("photo")
    photo = _wave_clip(root / "photo.mp4", LANDSCAPE, LANDSCAPE)
    film = _assembled(
        AssemblyClip(photo, 0.2), 2, _settings(LANDSCAPE, fill="blur", hdr=False), root
    )
    share = left_of_waves(_grey(film, LANDSCAPE))
    assert 0.2 < share < 0.7, share
    return share


@pytest.mark.parametrize("clips", [1, 2], ids=["single-clip encoder", "streaming encoder"])
@pytest.mark.parametrize(
    ("source", "film", "fill", "hdr"),
    [
        ((3840, 2160), LANDSCAPE, "blur", False),
        ((3840, 2160), LANDSCAPE, "blur", True),
        ((1280, 720), LANDSCAPE, "blur", True),
        ((640, 360), LANDSCAPE, "fit", False),
        ((2160, 3840), LANDSCAPE, "blur", False),
        ((2160, 3840), LANDSCAPE, "blur", True),
        ((2160, 3840), LANDSCAPE, "fit", False),
        ((3840, 2160), PORTRAIT, "blur", False),
        ((3840, 2160), SQUARE, "fit", False),
        ((360, 640), SQUARE, "blur", False),
    ],
)
def test_the_blur_leaves_as_much_of_a_video_as_of_a_photo(
    tmp_path, photo_share, source, film, fill, hdr, clips
):
    clip = _wave_clip(tmp_path / "source.mp4", source, film, hdr=hdr)

    made = _assembled(AssemblyClip(clip, 0.2), clips, _settings(film, fill=fill, hdr=hdr), tmp_path)
    frame = _grey(made, film)

    assert left_of_waves(frame) == pytest.approx(photo_share, rel=0.12)
    # Brightness is the source's: an HDR film's levels come through the blur untouched.
    assert middle(frame).mean() == pytest.approx(GREY, abs=3)


@pytest.mark.parametrize("clips", [1, 2], ids=["single-clip encoder", "streaming encoder"])
def test_a_turned_video_is_blurred_as_much(tmp_path, photo_share, clips):
    clip = _wave_clip(tmp_path / "source.mp4", (3840, 2160), LANDSCAPE, turned=True)

    made = _assembled(
        AssemblyClip(clip, 0.2, rotation_override=90),
        clips,
        _settings(LANDSCAPE, fill="blur", hdr=False),
        tmp_path,
    )

    assert left_of_waves(_grey(made, LANDSCAPE)) == pytest.approx(photo_share, rel=0.12)


@pytest.mark.parametrize("clips", [1, 2], ids=["single-clip encoder", "streaming encoder"])
def test_the_blur_fill_behind_a_video_shows_no_more_than_the_video(tmp_path, clips):
    clip = _wave_clip(tmp_path / "source.mp4", (2160, 3840), LANDSCAPE, length=FINE_WAVES)

    made = _assembled(
        AssemblyClip(clip, 0.2), clips, _settings(LANDSCAPE, fill="blur", hdr=False), tmp_path
    )
    frame = _grey(made, LANDSCAPE)

    picture_left = (LANDSCAPE[0] - round(fitted((2160, 3840), LANDSCAPE)[0])) // 2
    beside = frame[100:-100, 20 : picture_left - 20]
    # The Gaussian's own tail leaves 0.09 of waves this fine in a photo.
    assert left_of_waves(frame) < 0.11
    assert beside.std() / DRAWN < 0.11
    assert beside.mean() == pytest.approx(GREY, abs=6)


def test_the_opening_and_ending_backgrounds_get_the_same_blur(tmp_path, photo_share):
    clip = AssemblyClip(_wave_clip(tmp_path / "source.mp4", (3840, 2160), LANDSCAPE), 0.2)
    settings = _settings(LANDSCAPE, fill="blur", hdr=False)
    renderer = TitleBackgroundRenderer(settings, FFmpegProber(settings))

    opening = renderer.render_first_clip([clip], tmp_path, *LANDSCAPE, 30, None, 0.1)
    ending = renderer.render_last_clip([clip], tmp_path, *LANDSCAPE, 30, None, 0.1)

    for background in (opening, ending):
        assert left_of_waves(_grey(background, LANDSCAPE)) == pytest.approx(photo_share, rel=0.12)
