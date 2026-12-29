"""A photo, title, card, map or ending whose hardware encoder fails is still made, in software."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from immich_memories.processing.assembly_config import standalone_assembly_encoding_plan
from immich_memories.processing.encoding_plan import (
    EncodingPlan,
    HdrTransfer,
    OutputCodec,
)
from immich_memories.processing.hardware_encode import EncodeFailed
from immich_memories.processing.preparation_fallbacks import watching_fallbacks
from immich_memories.processing.software_fallback import (
    encoding_in_software_on_failure,
    falls_back_to_software,
)
from tests.integration.conftest import ffprobe_json, requires_ffmpeg

SIZE = (128, 72)
FPS = 10
SECONDS = 1.0
_TAGS = {HdrTransfer.HLG: "arib-std-b67", HdrTransfer.PQ: "smpte2084"}


def _broken(transfer: HdrTransfer = HdrTransfer.NONE) -> EncodingPlan:
    """Quick Sync with an option no encoder takes: FFmpeg refuses it on every machine."""
    return EncodingPlan(
        codec=OutputCodec.H265,
        encoder="hevc_qsv",
        encoder_args=("-global_quality", "no-number"),
        target_transfer=transfer,
        tone_map_to_sdr=False,
        pixel_format="yuv420p" if transfer is HdrTransfer.NONE else "p010le",
        container="mp4",
        crf=20,
    )


def _whole(path: Path, seconds: float = SECONDS) -> dict:
    """The clip's picture stream, after checking that every frame of it is there."""
    streams = ffprobe_json(path)["streams"]
    video = next(stream for stream in streams if stream["codec_type"] == "video")
    assert video["codec_name"] == "h264"
    assert int(video["nb_frames"]) == round(seconds * FPS)
    return video


def _photo(folder: Path, plan: EncodingPlan) -> Path:
    from immich_memories.photos.photo_pipeline import _stream_render_to_mp4
    from immich_memories.photos.renderer import KenBurnsParams

    # An HDR film's photo comes in 16 bits of linear light, an ordinary one in 8.
    most, depth = (65535, np.uint16) if plan.hdr else (255, np.uint8)
    light = np.linspace(0, most, SIZE[0], dtype=depth)
    picture = np.broadcast_to(light[None, :, None], (*SIZE[::-1], 3)).copy()
    _stream_render_to_mp4(
        picture, KenBurnsParams(fps=FPS, duration=SECONDS), folder / "photo.mp4", *SIZE,
        gain_map_hdr=plan.hdr, encoding_plan=plan, film_transfer=plan.target_transfer,
    )  # fmt: skip
    return folder / "photo.mp4"


def _generator(folder: Path, plan: EncodingPlan, fade_color: str = "white"):
    from immich_memories.titles.generator import TitleScreenConfig, TitleScreenGenerator

    config = TitleScreenConfig(
        resolution_width=SIZE[0],
        resolution_height=SIZE[1],
        fps=FPS,
        month_divider_duration=SECONDS,
        ending_duration=SECONDS,
        fade_color=fade_color,
        encoding_plan=plan,
    )
    generator = TitleScreenGenerator(config=config, output_dir=folder)
    generator._rendering._use_gpu = False
    return generator


def _card(folder: Path, plan: EncodingPlan) -> Path:
    return _generator(folder, plan).generate_month_divider(3).path


def _map(folder: Path, plan: EncodingPlan, animated: bool) -> Path:
    from immich_memories.titles.map_animation import _create_map_video, _FlyConfig

    here = _FlyConfig(interps=[lambda _: (128.0, 128.0, 1.0)], width=SIZE[0], height=SIZE[1])
    progress = [number / (FPS - 1) for number in range(FPS)]
    _create_map_video(here, folder / "map.mp4", progress, [0.0] * FPS, FPS, plan, animated)
    return folder / "map.mp4"


def _flown_map(folder: Path, plan: EncodingPlan) -> Path:
    return _map(folder, plan, animated=True)


def _still_map(folder: Path, plan: EncodingPlan) -> Path:
    return _map(folder, plan, animated=False)


def _last_clip(folder: Path) -> Path:
    clip = folder / "last.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         f"testsrc2=size={SIZE[0]}x{SIZE[1]}:rate={FPS}:duration=1", str(clip)],
        check=True, timeout=60,
    )  # fmt: skip
    return clip


def _ending(folder: Path, plan: EncodingPlan) -> Path:
    return _generator(folder, plan).generate_ending_screen(None, _last_clip(folder)).path


def _ending_without_a_clip(folder: Path, plan: EncodingPlan) -> Path:
    return _generator(folder, plan).generate_ending_screen().path


@requires_ffmpeg
@pytest.mark.parametrize("transfer", list(HdrTransfer))
@pytest.mark.parametrize(
    "made", [_photo, _card, _still_map, _flown_map, _ending, _ending_without_a_clip]
)
def test_a_clip_is_made_in_software_when_the_hardware_encoder_fails(
    made, transfer, tmp_path, monkeypatch, caplog
):
    # WHY: a map's land comes from a tile server; its encode is what this is about.
    monkeypatch.setattr(
        "immich_memories.titles.map_animation._render_satellite",
        lambda _lat, _lon, _zoom, w, h: Image.new("RGB", (w, h), (90, 120, 150)),
    )
    monkeypatch.setattr("immich_memories.titles.map_animation._LOOKAHEAD_VIEWS", 0)

    with caplog.at_level(logging.WARNING):
        path = made(tmp_path, _broken(transfer))

    video = _whole(path)
    if transfer is HdrTransfer.NONE:
        assert video["pix_fmt"] == "yuv420p"
    else:
        assert video["pix_fmt"] == "yuv420p10le"
        assert video["color_transfer"] == _TAGS[transfer]
    told = [r.getMessage() for r in caplog.records if "in software" in r.getMessage()]
    assert len(told) == 1
    # FFmpeg's own reason, not only that its pipe broke.
    assert "hevc_qsv failed" in told[0]
    assert "evice creation failed" in told[0] or "global_quality" in told[0]


@requires_ffmpeg
def test_the_pictures_behind_a_title_and_an_ending_are_made_too(tmp_path):
    from immich_memories.processing.assembly_config import AssemblyClip, AssemblySettings
    from immich_memories.processing.ffmpeg_prober import FFmpegProber
    from immich_memories.processing.title_background_renderer import TitleBackgroundRenderer

    settings = AssemblySettings(encoding_plan=_broken())
    renderer = TitleBackgroundRenderer(settings, FFmpegProber(settings))
    clips = [AssemblyClip(_last_clip(tmp_path), 1.0)]

    first = renderer.render_first_clip(clips, tmp_path, *SIZE, FPS, None, 0.5)
    last = renderer.render_last_clip(clips, tmp_path, *SIZE, FPS, None, 0.5)

    assert first is not None and last is not None
    _whole(first, 0.5)
    _whole(last, 0.5)


def test_a_title_drawn_on_the_gpu_opens_its_picture_again(tmp_path, monkeypatch):
    """The picture behind it is read once: the second try needs a reader of its own."""
    from immich_memories.titles import rendering_service
    from immich_memories.titles.renderer_kernels import KernelTitleConfig
    from immich_memories.titles.rendering_service import KernelRenderer

    opened, encoders = [], []

    class Reader:
        is_active = True

        def close(self):
            pass

    def background(*_args, **_kwargs):
        opened.append(Reader())
        return opened[-1]

    def create(*args, encoding_plan, **_kwargs):
        encoders.append((encoding_plan.encoder, args[3].background_reader))
        if encoding_plan.encoder == "hevc_qsv":
            raise EncodeFailed("Cannot allocate memory")
        return tmp_path / "title.mp4"

    rendering = _generator(tmp_path, _broken())._rendering
    rendering._use_gpu = True
    rendering._kernels = KernelRenderer(create, KernelTitleConfig, lambda: "Vulkan")
    # WHY: a GPU draws the frames; what a failed encode does next is what this is about.
    monkeypatch.setattr(rendering_service, "_background_reader", background)

    rendering.create_title_video(
        "March", None, rendering_service.TitleStyle(), tmp_path / "title.mp4", *SIZE, SECONDS, FPS,
        False, content_clip_path=tmp_path / "clip.mp4",
    )  # fmt: skip

    assert encoders == [("hevc_qsv", opened[0]), ("libx264", opened[1])]


def test_a_failed_software_encode_is_not_tried_again():
    tried = []

    def encode(plan):
        tried.append(plan.encoder)
        raise EncodeFailed("disk full")

    with pytest.raises(EncodeFailed, match="disk full"):
        encoding_in_software_on_failure(standalone_assembly_encoding_plan(), encode)
    assert tried == ["libx264"]


def test_a_picture_that_cannot_be_drawn_does_not_count_as_a_failed_encoder():
    tried = []

    def encode(plan):
        tried.append(plan.encoder)
        raise ValueError("no such picture")

    with pytest.raises(ValueError, match="no such picture"):
        encoding_in_software_on_failure(_broken(), encode)
    assert tried == ["hevc_qsv"]


def test_a_stalled_encoder_counts_and_the_preparation_notes_it():
    def encode(plan):
        if plan.encoder == "hevc_qsv":
            raise subprocess.TimeoutExpired("ffmpeg", 60)
        return plan.encoder

    with watching_fallbacks() as noted:
        assert encoding_in_software_on_failure(_broken(), encode) == "libx264"
    assert len(noted) == 1


def test_a_clip_without_a_plan_is_drawn_once_as_it_is():
    @falls_back_to_software
    def draw(name: str, encoding_plan: EncodingPlan | None = None) -> str:
        return f"{name} {encoding_plan}"

    assert draw("card") == "card None"
