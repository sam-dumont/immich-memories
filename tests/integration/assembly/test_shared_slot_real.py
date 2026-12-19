"""Two or three shots put on one canvas, each in its own cell, with one sound (#2468).

Sources are flat colours, so a probe of the output frame says which cell holds which
shot: the left cell's middle is the first shot, the right cell's the second, and the
seam between them is a soft blend of both.
"""

from __future__ import annotations

import json
import subprocess
import tracemalloc
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from immich_memories.api.models import AssetType
from immich_memories.config.models.render import PhotoConfig
from immich_memories.photos.photo_pipeline import render_single_photo
from immich_memories.processing import slot_timing
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.shared_slot_renderer import (
    compose_shared_slots,
    render_shared_slot,
)
from immich_memories.processing.shot_layout import SharedSlot, ShotLayout, cell_boxes
from tests.conftest import make_asset
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]


@pytest.fixture(autouse=True)
def _cells_in_place(monkeypatch):
    """Frames are probed with the cells in their boxes; a test below picks its own entrance."""
    monkeypatch.setattr(slot_timing, "SLOT_ENTRANCE", "none")


CANVAS = (640, 360)
FPS = 30
RED, BLUE, GREEN = (255, 0, 0), (0, 0, 255), (0, 200, 0)


def _video(path: Path, colour: str, seconds: float, *, size=(180, 320), sound=True) -> Path:
    audio = ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"] if sound else []
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c={colour}:s={size[0]}x{size[1]}:r={FPS}:d={seconds}",
            *audio,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", *(["-c:a", "aac"] if sound else []),
            "-shortest", str(path),
        ],
        check=True, capture_output=True,
    )  # fmt: skip
    return path


def _settings(plan: EncodingPlan | None = None) -> AssemblySettings:
    return AssemblySettings(
        encoding_plan=plan or standalone_assembly_encoding_plan(), scale_mode="blur"
    )


def _prober(settings: AssemblySettings) -> FFmpegProber:
    return FFmpegProber(settings, probe_cache=ProbeCache())


def _frame(path: Path, at: float, size=CANVAS) -> np.ndarray:
    raw = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-ss", str(at), "-i", str(path),
            "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, np.uint8).reshape(size[1], size[0], 3).astype(int)


def _streams(path: Path) -> dict[str, dict]:
    probe = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
            check=True,
            capture_output=True,
        ).stdout  # fmt: skip
    )
    return {stream["codec_type"]: stream for stream in probe["streams"]}


def _near(pixel: np.ndarray, colour: tuple[int, int, int], tolerance: int = 40) -> bool:
    return bool(np.all(np.abs(pixel - np.array(colour)) <= tolerance))


def _middle(frame: np.ndarray, box) -> np.ndarray:
    return frame[box.y + box.height // 2, box.x + box.width // 2]


def test_two_portrait_videos_play_side_by_side_with_the_longer_one_s_sound(tmp_path):
    long = AssemblyClip(_video(tmp_path / "red.mp4", "red", 3.0), 3.0, asset_id="red")
    short = AssemblyClip(
        _video(tmp_path / "blue.mp4", "blue", 2.4, sound=False), 2.4, asset_id="blue"
    )
    settings = _settings()

    shared = render_shared_slot([long, short], CANVAS, FPS, settings, _prober(settings), tmp_path)

    left, right = cell_boxes(CANVAS, 2)
    frame = _frame(shared.path, 1.0)
    assert _near(_middle(frame, left), RED)
    assert _near(_middle(frame, right), BLUE)
    # The seam is a soft blend of both shots, never a black line.
    seam = frame[CANVAS[1] // 2, left.x + left.width : right.x]
    assert seam.size
    # The seam shows the slot's wash, a mix of both shots, never a black line.
    assert seam.max(axis=-1).min() > 60
    assert np.all(seam[:, 0] > 40) and np.all(seam[:, 2] > 40)
    # The shorter video holds its last frame for the rest of the slot.
    assert _near(_middle(_frame(shared.path, 2.9), right), BLUE)

    streams = _streams(shared.path)
    assert (int(streams["video"]["width"]), int(streams["video"]["height"])) == CANVAS
    assert float(streams["video"]["duration"]) == pytest.approx(3.0, abs=0.05)
    # One sound, the long video's, lasting the whole slot: picture and sound end together.
    assert float(streams["audio"]["duration"]) == pytest.approx(3.0, abs=0.1)
    assert shared.duration == pytest.approx(3.0)
    assert shared.asset_id == "red"
    assert [cell.asset_id for cell in shared.cells] == ["red", "blue"]
    assert not shared.is_photo


def test_cells_drift_in_over_the_slot_s_wash_and_rest_for_the_hold(tmp_path):
    red = AssemblyClip(_video(tmp_path / "r.mp4", "red", 3.0), 3.0, asset_id="r")
    blue = AssemblyClip(_video(tmp_path / "b.mp4", "blue", 3.0), 3.0, asset_id="b")
    settings = _settings()

    shared = render_shared_slot(
        [red, blue], CANVAS, FPS, settings, _prober(settings), tmp_path, entrance="drift"
    )

    left, right = cell_boxes(CANVAS, 2)
    opening = _frame(shared.path, 0.0)
    # The slot opens on its wash, each side its own shot's colour, never black; the
    # cells drift in out of it.
    for pixel in (opening[2, 2], _middle(opening, left)):
        assert pixel[0] > 150 and pixel[2] < 100
    assert _middle(opening, right)[2] > 150 and _middle(opening, right)[0] < 100
    held = _frame(shared.path, 1.5)
    assert _near(_middle(held, left), RED) and _near(_middle(held, right), BLUE)


def test_a_slot_meets_the_joins_on_either_side_with_its_wash(tmp_path):
    red = AssemblyClip(
        _topped_video(tmp_path / "r.mp4", 3.0, size=(320, 360)),
        3.0,
        asset_id="r",
        speech=((0.5, 1.5),),
    )
    blue = AssemblyClip(_video(tmp_path / "b.mp4", "blue", 3.0), 3.0, asset_id="b")
    settings = _settings()

    shared = render_shared_slot(
        [red, blue], CANVAS, FPS, settings, _prober(settings), tmp_path, (1.0, 1.0)
    )

    # The cells start fading in under the last half second of the fade and finish past
    # it, hold their 3 s less half a second, and fade out the same way.
    assert shared.duration == pytest.approx(5.2)
    assert shared.cells_landed == pytest.approx((1.35, 3.85))
    left, _ = cell_boxes(CANVAS, 2)
    # The red shot's white band shows sharp only in the cell; the wash has blurred it
    # away into the red, so it shows there neither white nor black.
    band = left.y + 3
    for seconds in (0.2, 5.0):
        washed = _frame(shared.path, seconds)[band, left.x + left.width // 2]
        assert washed[0] > 150 and washed[1] < 200
    assert _near(_frame(shared.path, 2.5)[band, left.x + left.width // 2], (255, 255, 255))
    # One sound for the slot: no J or L cut reads the first shot's speech across it.
    assert shared.speech == () and shared.sound_margins is None


def test_cells_slide_in_from_top_and_bottom_on_the_same_frames(tmp_path):
    red = AssemblyClip(
        _topped_video(tmp_path / "r.mp4", 3.0, size=(320, 360), bottom=True), 3.0, asset_id="r"
    )
    blue = AssemblyClip(
        _topped_video(tmp_path / "b.mp4", 3.0, size=(320, 360), colour="blue"), 3.0, asset_id="b"
    )
    settings = _settings()

    shared = render_shared_slot(
        [red, blue], CANVAS, FPS, settings, _prober(settings), tmp_path, (0.5, 0.5), "slide"
    )

    left, right = cell_boxes(CANVAS, 2)
    frame = _frame(shared.path, 0.6).astype(int)
    # Each cell's white band rides at its leading edge: where it is says how far in it is.
    red_white = np.flatnonzero((frame[:, left.x + left.width // 2] > 200).all(axis=-1))
    blue_white = np.flatnonzero((frame[:, right.x + right.width // 2] > 200).all(axis=-1))
    # Partway in: the red cell coming down from the top, the blue one up from the
    # bottom, both the same share of their way.
    red_away = (left.y + left.height - red_white.max() - 1) / (left.y + left.height)
    blue_away = (blue_white.min() - right.y) / (CANVAS[1] - right.y)
    assert 0.05 < red_away < 0.95
    assert red_away == pytest.approx(blue_away, abs=0.02)
    held = _frame(shared.path, 1.5)
    assert _near(_middle(held, left), RED) and _near(_middle(held, right), BLUE)
    # Each end's fade and the slide's fast part past it (1.1 s) is added around the 3 s,
    # less a quarter second each.
    assert shared.duration == pytest.approx(4.7)
    assert shared.cells_landed == pytest.approx((1.1, 3.6))


def _topped_video(
    path: Path, seconds: float, size=(180, 320), colour="red", *, bottom=False
) -> Path:
    """A phone video of one colour with a white band across its top (or bottom) tenth."""
    band = size[1] // 10
    top = size[1] - band if bottom else 0
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c={colour}:s={size[0]}x{size[1]}:r={FPS}:d={seconds}",
            "-vf", f"drawbox=x=0:y={top}:w=iw:h={band}:color=white:t=fill",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ],
        check=True, capture_output=True,
    )  # fmt: skip
    return path


def test_a_video_fills_its_cell_by_cropping_whatever_the_film_s_look(tmp_path):
    """No blur or bars inside a cell: a 9:16 video in a wider cell loses its top and
    bottom, centred, as there is no framing for videos."""
    topped = AssemblyClip(_topped_video(tmp_path / "top.mp4", 2.0), 2.0, asset_id="top")
    other = AssemblyClip(_video(tmp_path / "b.mp4", "blue", 2.0), 2.0, asset_id="b")
    settings = _settings()

    shared = render_shared_slot([topped, other], CANVAS, FPS, settings, _prober(settings), tmp_path)

    left, _ = cell_boxes(CANVAS, 2)
    frame = _frame(shared.path, 1.0)
    for x in (left.x + 4, left.x + left.width // 2, left.x + left.width - 4):
        assert _near(frame[left.y + 2, x], RED)
        assert _near(frame[CANVAS[1] // 2, x], RED)


def _photo_cell(tmp_path: Path, name: str, colour: tuple[int, int, int], box, seconds: float):
    from PIL import Image

    source = tmp_path / f"{name}.jpg"
    Image.new("RGB", (300, 400), colour).save(source)
    asset = make_asset(name).model_copy(update={"type": AssetType.IMAGE})
    clip = render_single_photo(
        asset,
        PhotoConfig(duration=seconds),
        box.width,
        box.height,
        tmp_path,
        None,
        fps=FPS,
        source_path=source,
        encoding_plan=standalone_assembly_encoding_plan(),
    )
    assert clip is not None
    return clip


def test_three_shots_of_both_kinds_fill_three_cells(tmp_path):
    boxes = cell_boxes(CANVAS, 3)
    stills = [
        _photo_cell(tmp_path, "green", GREEN, boxes[0], 2.0),
        _photo_cell(tmp_path, "blue", BLUE, boxes[2], 2.0),
    ]
    video = AssemblyClip(_video(tmp_path / "red.mp4", "red", 2.0), 2.0, asset_id="red")
    settings = _settings()

    shared = render_shared_slot(
        [stills[0], video, stills[1]], CANVAS, FPS, settings, _prober(settings), tmp_path
    )

    frame = _frame(shared.path, 1.0)
    for box, colour in zip(boxes, (GREEN, RED, BLUE), strict=True):
        assert _near(_middle(frame, box), colour)
    assert "audio" in _streams(shared.path)


def test_a_slot_of_stills_is_silent_and_counts_as_a_photo(tmp_path):
    boxes = cell_boxes(CANVAS, 2)
    stills = [
        _photo_cell(tmp_path, "green", GREEN, boxes[0], 1.0),
        _photo_cell(tmp_path, "blue", BLUE, boxes[1], 1.0),
    ]
    settings = _settings()

    shared = render_shared_slot(stills, CANVAS, FPS, settings, _prober(settings), tmp_path)

    assert "audio" not in _streams(shared.path)
    assert shared.is_photo


def test_landscape_shots_stack_on_a_portrait_canvas(tmp_path):
    canvas = (360, 640)
    top = AssemblyClip(_video(tmp_path / "r.mp4", "red", 1.0, size=(320, 180)), 1.0, asset_id="r")
    low = AssemblyClip(_video(tmp_path / "b.mp4", "blue", 1.0, size=(320, 180)), 1.0, asset_id="b")
    settings = _settings()

    shared = render_shared_slot([top, low], canvas, FPS, settings, _prober(settings), tmp_path)

    upper, lower = cell_boxes(canvas, 2)
    frame = _frame(shared.path, 0.5, canvas)
    assert upper.y < lower.y
    assert _near(_middle(frame, upper), RED)
    assert _near(_middle(frame, lower), BLUE)


def test_an_hdr_film_s_slot_keeps_ten_bits_and_its_transfer(tmp_path):
    plan = EncodingPlan(
        codec=OutputCodec.H265,
        encoder="libx265",
        encoder_args=("-preset", "ultrafast", "-crf", "28"),
        target_transfer=HdrTransfer.HLG,
        tone_map_to_sdr=False,
        pixel_format="yuv420p10le",
        container="mp4",
    )
    cells = [
        AssemblyClip(_video(tmp_path / "r.mp4", "red", 1.0), 1.0, asset_id="r"),
        AssemblyClip(_video(tmp_path / "b.mp4", "blue", 1.0), 1.0, asset_id="b"),
    ]
    settings = _settings(plan)

    shared = render_shared_slot(cells, CANVAS, FPS, settings, _prober(settings), tmp_path)

    video = _streams(shared.path)["video"]
    assert video["pix_fmt"] == "yuv420p10le"
    assert video["color_transfer"] == "arib-std-b67"
    frame = _frame(shared.path, 0.5)
    left, right = cell_boxes(CANVAS, 2)
    assert _middle(frame, left)[0] > _middle(frame, left)[2]
    assert _middle(frame, right)[2] > _middle(frame, right)[0]


def test_a_slot_left_with_one_shot_plays_it_alone(tmp_path):
    alone = AssemblyClip(_video(tmp_path / "r.mp4", "red", 1.0), 1.0, asset_id="r")
    layout = ShotLayout(CANVAS, (SharedSlot(("r", "gone"), 1.0),))
    settings = _settings()

    clips = compose_shared_slots(
        [alone], layout, CANVAS, FPS, settings, _prober(settings), tmp_path
    )

    assert clips == [alone]


def test_a_slot_is_one_shot_to_the_title_check_and_a_still_moves_through_it(tmp_path):
    """A certified Live interval inside a slot plays whole in its cell; the title pass
    checks the film's shots, so the slot's shots leave its list. A still shorter than
    the slot keeps moving for the slot's whole length."""
    boxes = cell_boxes(CANVAS, 2)
    video = AssemblyClip(_video(tmp_path / "red.mp4", "red", 2.0), 2.0, asset_id="red")
    still = replace(_photo_cell(tmp_path, "blue", BLUE, boxes[1], 2.0), duration=1.0)
    settings = _settings()
    settings.certified_content_intervals.update({"red": (0.0, 2.0), "other": (0.0, 1.0)})
    layout = ShotLayout(CANVAS, (SharedSlot(("red", "blue"), 2.0),))

    clips = compose_shared_slots(
        [video, still], layout, CANVAS, FPS, settings, _prober(settings), tmp_path
    )

    assert [clip.cells for clip in clips] == [(video, still)]
    # Fades to the opening title and the ending card on either side: the cells' way in and
    # out adds 0.6 s at each end.
    assert clips[0].duration == pytest.approx(3.2, abs=1 / FPS)
    assert settings.certified_content_intervals == {"other": (0.0, 1.0)}
    # Past the still's own second, and before the cells go back into the wash for
    # the fade to the ending card.
    assert _near(_middle(_frame(clips[0].path, 1.1), boxes[1]), BLUE)


def test_a_4k_slot_holds_one_frame_per_cell_in_memory(tmp_path):
    canvas = (3840, 2160)
    cells = [
        AssemblyClip(
            _video(tmp_path / f"{c}.mp4", c, 0.5, size=(1080, 1920), sound=False), 0.5, asset_id=c
        )
        for c in ("red", "blue")
    ]
    settings = _settings()
    prober = _prober(settings)

    tracemalloc.start()
    try:
        render_shared_slot(cells, canvas, FPS, settings, prober, tmp_path)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    # One 4K 4:2:0 canvas is 12.4 MB and each cell's two decode slots 6.2 MB: a slot
    # that kept its frames would pass 180 MB within half a second.
    assert peak < 80 * 1024 * 1024, f"peak {peak / 2**20:.0f} MiB"
