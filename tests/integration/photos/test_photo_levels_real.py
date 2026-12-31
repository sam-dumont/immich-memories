"""A photo keeps its levels in the film, with a gain map or without (#2344).

A plain SDR JPEG is rendered through the generator's photo path, then measured as
decoded pixels: in an SDR film straight from the photo clip, in an HDR film after
the streaming assembler has placed it next to PQ video.
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from immich_memories.config.loader import Config
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.hdr_utilities import check_zscale_available
from tests import test_generate_route_map as maps
from tests.integration.conftest import requires_ffmpeg
from tests.integration.features.film_probe import video_stream

map_studio, map_ground = maps.studio, maps.ground

pytestmark = [pytest.mark.integration, requires_ffmpeg]

WIDTH, HEIGHT, FPS = 128, 96, 10
# Black, a mid grey and white of a grey card, as 8-bit sRGB.
GREY_CARD = (0, 128, 255)
_MARKS = {
    HdrTransfer.PQ: "smpte2084",
    HdrTransfer.HLG: "arib-std-b67",
    HdrTransfer.NONE: "bt709",
}


def _grey_card(tmp_path: Path, level: int) -> Path:
    # WHY: a flat card makes the Ken Burns move and the blur bands invisible,
    # so the centre pixel measures the transfer alone.
    path = tmp_path / f"card_{level}.png"
    Image.new("RGB", (WIDTH * 2, HEIGHT * 2), (level, level, level)).save(path)
    return path


def _photo_clip(tmp_path: Path, level: int, *, codec: str):
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_photos import render_photo_as_clip
    from immich_memories.processing.output_canvas import OutputCanvas
    from tests.conftest import make_clip

    work = tmp_path / f"{codec}_{level}"
    work.mkdir()
    params = GenerationParams(
        clips=[],
        output_path=work / "film.mp4",
        config=Config(
            hardware={"enabled": False},
            photos={"duration": 1},
            output={"codec": codec, "hdr_mode": "auto"},
        ),
        output_canvas=OutputCanvas(WIDTH, HEIGHT, "landscape"),
    )
    clip = render_photo_as_clip(
        make_clip(f"card-{level}"), params, work, source_path=_grey_card(work, level)
    )
    assert clip is not None
    return clip


def _centre_luma(path: Path, pix_fmt: str) -> int:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-frames:v", "1"]
        + ["-f", "rawvideo", "-pix_fmt", pix_fmt, "-"],
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout
    dtype = np.uint16 if pix_fmt.endswith("10le") else np.uint8
    luma = np.frombuffer(raw, dtype)[: WIDTH * HEIGHT].reshape(HEIGHT, WIDTH)
    return int(np.median(luma[HEIGHT // 4 : 3 * HEIGHT // 4, WIDTH // 4 : 3 * WIDTH // 4]))


def _pq_code(nits: float) -> int:
    """The 10-bit TV-range PQ code value for an absolute luminance."""
    m1, m2, c1, c2, c3 = 0.1593017578125, 78.84375, 0.8359375, 18.8515625, 18.6875
    y = (nits / 10000) ** m1
    return round(64 + 876 * ((c1 + c2 * y) / (1 + c3 * y)) ** m2)


@pytest.mark.feature("photos.full-brightness")
@pytest.mark.parametrize("level", GREY_CARD)
def test_an_sdr_film_keeps_the_photos_levels(tmp_path, level):
    clip = _photo_clip(tmp_path, level, codec="h264")

    expected = round(16 + 219 * level / 255)
    assert abs(_centre_luma(clip.path, "yuv420p") - expected) <= 2


@pytest.mark.feature("photos.full-brightness")
def test_photo_white_lands_at_diffuse_white_in_an_hdr_film(tmp_path):
    from immich_memories.processing.streaming_assembler import StreamingSettings, assemble_streaming

    if not check_zscale_available():
        pytest.skip("an HDR film needs zscale")
    clip = _photo_clip(tmp_path, 255, codec="h265")
    film = tmp_path / "film.mp4"
    settings = StreamingSettings(
        clips=[clip],
        transitions=[],
        output_path=film,
        width=WIDTH,
        height=HEIGHT,
        fps=FPS,
        fade_duration=0.0,
        encoding_plan=EncodingPlan(
            codec=OutputCodec.H265,
            encoder="libx265",
            encoder_args=("-crf", "4", "-preset", "ultrafast"),
            target_transfer=HdrTransfer.PQ,
            tone_map_to_sdr=False,
            pixel_format="yuv420p10le",
            container="mp4",
        ),
        scale_mode="black",
    )
    assemble_streaming(settings)

    # WHY: SDR reference white belongs at 203 nits (ITU-R BT.2408) in a PQ film.
    assert abs(_centre_luma(film, "yuv420p10le") - _pq_code(203)) <= 4


def _film_plan(transfer: HdrTransfer) -> EncodingPlan:
    hdr = transfer is not HdrTransfer.NONE
    return EncodingPlan(
        codec=OutputCodec.H265 if hdr else OutputCodec.H264,
        encoder="libx265" if hdr else "libx264",
        encoder_args=("-crf", "4", "-preset", "ultrafast"),
        target_transfer=transfer,
        tone_map_to_sdr=not hdr,
        pixel_format="yuv420p10le" if hdr else "yuv420p",
        container="mp4",
    )


def _gain_mapped_card(tmp_path: Path, gain: int) -> Path:
    """A white Ultra HDR card: the gain map leaves it at SDR white (0) or brightens it (255)."""
    import io

    base, boost = io.BytesIO(), io.BytesIO()
    size = (WIDTH * 2, HEIGHT * 2)
    Image.new("RGB", size, "white").save(base, "JPEG", quality=95, comment=b"hdrgm:Version=1.0")
    Image.new("L", size, gain).save(boost, "JPEG", quality=95)
    path = tmp_path / "gain-mapped.jpg"
    path.write_bytes(base.getvalue() + boost.getvalue())
    return path


def _still_luma(tmp_path: Path, source: Path, transfer: HdrTransfer) -> int:
    from immich_memories.config.models.render import PhotoConfig
    from immich_memories.photos.photo_pipeline import render_single_photo
    from tests.conftest import make_asset

    if not check_zscale_available():
        pytest.skip("the photo's transfer conversion needs zscale")
    plan = _film_plan(transfer)
    clip = render_single_photo(
        make_asset("card"), PhotoConfig(duration=1), WIDTH, HEIGHT, tmp_path, None, FPS,
        source_path=source, encoding_plan=plan,
    )  # fmt: skip
    assert clip is not None
    assert video_stream(clip.path)["color_transfer"] == _MARKS[transfer], "another kind of clip"
    return _centre_luma(clip.path, plan.pixel_format)


# WHY these codes: PQ and HLG follow from their curves. In a standard film a gain-mapped
# photo is the standard picture in its own file, so white is white whatever the gain;
# 182 and 209 stood here, the levels of a tone map no phone applies (#3445). FFmpeg 6.1 wrote the
# still's PQ picture in full range, which the next step read as limited: every photo came out
# brighter and more contrasted (594 for PQ white).
@pytest.mark.feature("photos.full-brightness")
@pytest.mark.parametrize(
    ("gain", "transfer", "expected"),
    [
        (0, HdrTransfer.PQ, _pq_code(203)),
        (0, HdrTransfer.HLG, 721),
        (0, HdrTransfer.NONE, 235),
        (255, HdrTransfer.PQ, _pq_code(406)),
        (255, HdrTransfer.HLG, 818),
        (255, HdrTransfer.NONE, 235),
    ],
)
def test_a_gain_mapped_photo_keeps_its_levels_in_every_film(tmp_path, gain, transfer, expected):
    source = _gain_mapped_card(tmp_path, gain)

    luma = _still_luma(tmp_path, source, transfer)
    assert abs(luma - expected) <= 3, luma


@pytest.mark.feature("photos.full-brightness")
@pytest.mark.parametrize(
    ("transfer", "expected"),
    [(HdrTransfer.PQ, _pq_code(203)), (HdrTransfer.HLG, 721), (HdrTransfer.NONE, 235)],
)
def test_a_photo_without_a_gain_map_keeps_white_in_every_film(tmp_path, transfer, expected):
    source = _grey_card(tmp_path, 255)

    luma = _still_luma(tmp_path, source, transfer)
    assert abs(luma - expected) <= 3, luma


@pytest.mark.usefixtures("map_ground")
@pytest.mark.parametrize(
    ("gain", "transfer", "expected"),
    [
        (0, HdrTransfer.PQ, _pq_code(203)),
        (0, HdrTransfer.HLG, 721),
        (255, HdrTransfer.PQ, _pq_code(406)),
        (255, HdrTransfer.HLG, 818),
        (255, HdrTransfer.NONE, 235),
    ],
)
def test_a_gain_mapped_photo_on_the_map_keeps_its_light(
    tmp_path, map_studio, gain, transfer, expected, monkeypatch
):
    from immich_memories.generate_extra_pictures import PictureFile
    from immich_memories.generate_route_map import draw_route_map
    from immich_memories.route_map import render

    if not check_zscale_available():
        pytest.skip("the photo's transfer conversion needs zscale")
    # WHY: limit the map to one worker even on a large builder.
    monkeypatch.setattr(render, "available_cpus", lambda: 1)
    asked, files = maps._with_pictures(map_studio, tmp_path, (256, 192))
    files.pictures["pink-0"] = PictureFile(None, _gain_mapped_card(tmp_path, gain))
    plan = _film_plan(transfer)
    files.settings.encoding_plan = plan
    clip = draw_route_map(asked, (), replace(files, params=replace(files.params, photo_fps=5)))
    assert video_stream(clip.path)["color_transfer"] == _MARKS[transfer]

    # Sample the brightest broad patch once a second. Only the card can fill that much of a frame.
    raw = subprocess.run(  # noqa: S603
        ["ffmpeg", "-v", "error", "-i", str(clip.path), "-vf", "fps=1,scale=160:90"]
        + ["-pix_fmt", plan.pixel_format, "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
    ).stdout
    dtype = "<u2" if plan.hdr else "u1"
    luma = np.frombuffer(raw, dtype).reshape(-1, 135, 160)[:, :90]
    brightest = np.quantile(luma, 0.95, axis=(1, 2))
    assert abs(brightest.max() - expected) <= 4, brightest
