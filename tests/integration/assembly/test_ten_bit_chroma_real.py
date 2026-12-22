"""Every pixel of a 10-bit film keeps its own colour, read off the frames themselves.

In 10-bit 4:2:0 a crop that starts on an odd column begins half a chroma sample in, so
every colour in the picture reads as noise and clips to magenta. Two places can ask for
one: the blurred fill around a shot, and a shared slot's cell. The sources are flat, so a
single wrong sample shows.
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    TransitionType,
)
from immich_memories.processing.assembly_engine import AssemblyEngine
from immich_memories.processing.clip_encoder import ClipEncoder
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.hardware import HWAccelBackend, detect_hardware_acceleration
from immich_memories.processing.hdr_utilities import get_colorspace_filter
from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.shared_slot_renderer import compose_shared_slots
from immich_memories.processing.shot_layout import SharedSlot, ShotLayout, cell_boxes
from immich_memories.processing.streaming_frame_decoder import make_decoder
from immich_memories.processing.title_inserter import TitleInserter
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]

FPS = 30
PORTRAIT = (1080, 1920)
# Flat pictures as 10-bit (Y, U, V), well inside video range.
SAND, SEA, GRASS = (600, 470, 560), (420, 640, 440), (500, 420, 430)


def _flat(path: Path, colour: tuple[int, int, int], size: tuple[int, int], seconds: float) -> Path:
    """A flat PQ film as preparation writes its own HDR stills, or a phone its HEVC."""
    y, u, v = colour
    hevc = path.suffix == ".mov"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi",
            "-i", f"color=c=gray:s={size[0]}x{size[1]}:r={FPS}:d={seconds},format=yuv420p10le,"
            f"geq=lum={y}:cb={u}:cr={v},"
            "setparams=range=tv:color_primaries=bt2020:colorspace=bt2020nc:color_trc=smpte2084",
            "-c:v", "libx265" if hevc else "libx264", "-preset", "ultrafast",
            *(["-tag:v", "hvc1", "-x265-params", "log-level=error"] if hevc else ["-qp", "4"]),
            str(path),
        ],
        check=True, capture_output=True,
    )  # fmt: skip
    return path


def _seconds(path: Path) -> float:
    probe = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]
    return float(subprocess.check_output([*probe, str(path)], text=True))


def _planes(raw: np.ndarray, size: tuple[int, int], pix_fmt: str) -> list[np.ndarray]:
    """One 10-bit frame's Y, U and V planes, from either layout the pipe carries."""
    width, height = size
    samples = np.ascontiguousarray(raw).reshape(-1).view(np.uint16)
    luma, chroma = samples[: width * height], samples[width * height :]
    if pix_fmt == "p010le":
        parts = [luma >> 6, chroma[0::2] >> 6, chroma[1::2] >> 6]
    else:
        half = len(chroma) // 2
        parts = [luma, chroma[:half], chroma[half:]]
    shapes = [(height, width)] + [(height // 2, width // 2)] * 2
    return [part.reshape(shape).astype(int) for part, shape in zip(parts, shapes, strict=True)]


def _capabilities() -> list:
    software = pytest.param(None, id="software")
    found = detect_hardware_acceleration()
    if found.backend is HWAccelBackend.NONE:
        return [software]
    return [software, pytest.param(found, id=found.backend.value)]


@pytest.mark.parametrize("capabilities", _capabilities())
@pytest.mark.parametrize("pix_fmt", ["yuv420p10le", "p010le"])
@pytest.mark.parametrize(
    ("source", "canvas", "scale_mode"),
    [
        # A phone's screen recording, and a still drawn for a stacked cell, in a portrait film.
        pytest.param((2532, 1170), PORTRAIT, "blur", id="fill-screen-recording"),
        pytest.param((1036, 916), PORTRAIT, "blur", id="fill-cell"),
        pytest.param((1920, 1080), PORTRAIT, "blur", id="fill-16-9"),
        # A 3:2 video cropped to a stacked cell.
        pytest.param((1620, 1080), (1036, 916), "cover", id="cell-3-2"),
    ],
)
def test_a_ten_bit_shot_keeps_its_colour_over_the_whole_canvas(
    tmp_path, source, canvas, scale_mode, pix_fmt, capabilities
):
    path = _flat(tmp_path / "shot.mov", SAND, source, 0.2)
    ctx = SimpleNamespace(
        hdr_type="pq",
        pix_fmt="yuv420p10le",
        clip_hdr_types=["pq"],
        clip_primaries=["bt2020"],
        colorspace_filter=get_colorspace_filter("pq"),
        decode_capabilities=capabilities,
    )
    decoder = make_decoder(
        AssemblyClip(path, 0.2), 0, *canvas, FPS, ctx, scale_mode=scale_mode, hdr_type="pq",
        probe_cache=ProbeCache(), planar_sdr=True, hdr_pipe_format=pix_fmt,
    )  # fmt: skip

    frame = np.array(next(iter(decoder)))

    for plane, value in zip(_planes(frame, canvas, pix_fmt), SAND, strict=True):
        assert np.abs(plane - value).max() <= 8


class _DrawsTheLeadAlone:
    """What the run has for a photo at a new length: one picture, whatever shared its screen."""

    SPARE = 0.1

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self.drawn: list[str] = []

    def can(self, clip: AssemblyClip) -> bool:
        return clip.is_photo

    def __call__(self, clip: AssemblyClip) -> AssemblyClip:
        self.drawn.append(clip.asset_id)
        box = cell_boxes(PORTRAIT, len(clip.cells))[0] if clip.cells else None
        size = (box.width, box.height) if box else PORTRAIT
        colour = {"lead": SAND, "first": GRASS, "last": GRASS}[clip.asset_id]
        path = self._folder / f"{clip.asset_id}-again.mp4"
        return replace(clip, path=_flat(path, colour, size, clip.duration + self.SPARE))


def test_a_shared_slot_of_stills_shows_both_in_a_ten_bit_film_cut_to_the_beat(tmp_path):
    """The slot's file already holds both pictures. Drawn again to land its cut on the beat,
    it came back as its first photo alone, in the middle of a magenta frame."""
    boxes = cell_boxes(PORTRAIT, 2)
    cell = (boxes[0].width, boxes[0].height)
    seconds = 1.7
    stills = [
        AssemblyClip(_flat(tmp_path / f"{name}.mp4", colour, size, seconds), seconds,
                     asset_id=name, is_photo=True)
        for name, colour, size in (
            ("first", GRASS, PORTRAIT), ("lead", SAND, cell), ("partner", SEA, cell),
            ("last", GRASS, PORTRAIT),
        )
    ]  # fmt: skip
    redraw = _DrawsTheLeadAlone(tmp_path)
    settings = AssemblySettings(
        encoding_plan=EncodingPlan(
            codec=OutputCodec.H265,
            encoder="libx265",
            encoder_args=("-preset", "ultrafast", "-crf", "12"),
            target_transfer=HdrTransfer.PQ,
            tone_map_to_sdr=False,
            pixel_format="yuv420p10le",
            container="mp4",
        ),
        transition=TransitionType.CUT,
        predecided_transitions=["cut", "cut"],
        transition_duration=0.5,
        auto_resolution=False,
        target_resolution=PORTRAIT,
        normalize_clip_audio=False,
        scale_mode="blur",
        beat_times=tuple(i * 0.5 for i in range(20)),
        beat_period=0.5,
        still_lengths=redraw,
    )
    prober = FFmpegProber(settings, probe_cache=ProbeCache())
    layout = ShotLayout(PORTRAIT, (SharedSlot(("lead", "partner"), seconds),))
    clips = compose_shared_slots(stills, layout, PORTRAIT, FPS, settings, prober, tmp_path)
    slot = clips[1]
    engine = AssemblyEngine(settings, prober, ClipEncoder(settings, prober))

    film = TitleInserter(settings, prober).assemble_with_titles(
        clips, tmp_path / "film.mp4", engine.assemble_scalable
    )

    # The photo before it still moves its cut onto the beat.
    assert redraw.drawn == ["first"]
    first = _seconds(tmp_path / "first-again.mp4") - _DrawsTheLeadAlone.SPARE
    raw = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-ss", f"{first + slot.duration / 2:.3f}", "-i", str(film),
            "-frames:v", "1", "-pix_fmt", "yuv420p10le", "-f", "rawvideo", "-",
        ],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    planes = _planes(np.frombuffer(raw, np.uint8), PORTRAIT, "yuv420p10le")
    for box, colour in zip(boxes, (SAND, SEA), strict=True):
        for plane, value, scale in zip(planes, colour, (1, 2, 2), strict=True):
            inside = plane[
                (box.y + 20) // scale : (box.y + box.height - 20) // scale,
                (box.x + 20) // scale : (box.x + box.width - 20) // scale,
            ]
            assert np.abs(inside - value).max() <= 12
    # Around the cells is their wash: between the two colours, never clipped.
    for plane, low, high in zip(planes[1:], (470, 440), (640, 560), strict=True):
        assert low - 12 <= plane.min() and plane.max() <= high + 12
