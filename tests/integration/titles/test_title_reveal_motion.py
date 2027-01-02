"""A title that opens on a moving video reveals it in smooth slow motion.

The deblur ends on the first clip, so the last stretch of the title is the clip
coming into focus in slow motion. A camera pan seen there has to advance on
every frame along the slow-motion curve and reach the clip's own speed at the
cut. Cross-fading slowed-down source frames can't do that: two frames twelve
pixels apart blended together are a double exposure, not a picture halfway
between them, so the pan held for two frames and jumped a whole frame on the
third, then sped up at the cut (#2389).

Each test renders a whole film through the assembler, opening on a clip that
pans across a random texture at a known speed, and finds every frame's place on
that texture. The title plays the clip's first half-second, so source frame s
sits at s times the pan speed.

Run: make test-integration-titles
"""

from __future__ import annotations

import math
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

os.environ["IMMICH_FORCE_CPU"] = "1"

from immich_memories.processing.assembly_config import (  # noqa: E402
    AssemblyClip,
    AssemblySettings,
    TitleScreenSettings,
    TransitionType,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.video_assembler import VideoAssembler  # noqa: E402
from immich_memories.titles.kernels import KERNELS_AVAILABLE  # noqa: E402
from tests.integration.conftest import requires_ffmpeg  # noqa: E402
from tests.integration.titles.conftest import ffprobe_stream  # noqa: E402

pytestmark = [
    pytest.mark.integration,
    requires_ffmpeg,
]

WIDTH, HEIGHT = 320, 180
PAN_PX_PER_FRAME = 8
CLIP_SECONDS = 3.0
TITLE_SECONDS = 3.5
BORROWED_SECONDS = 0.5
# How far a frame may sit from where the slow-motion curve puts it.
PLACE_TOLERANCE = 0.25 * PAN_PX_PER_FRAME
# Rows below the title text, where only the background shows.
BAND = slice(int(HEIGHT * 0.72), int(HEIGHT * 0.95))


def _texture(path: Path, width: int) -> np.ndarray:
    """A smooth random texture with no repeating pattern to mismatch against."""
    rng = np.random.default_rng(2389)
    noise = rng.uniform(0, 255, (HEIGHT, width, 3)).astype(np.float32)
    texture = cv2.GaussianBlur(noise, (0, 0), 3)
    texture = cv2.normalize(texture, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    cv2.imwrite(str(path), texture)
    return cv2.cvtColor(texture, cv2.COLOR_BGR2GRAY).astype(np.float32)


def _panning_clip(
    texture: Path, out: Path, fps: int, seconds: float, speed: float = PAN_PX_PER_FRAME
) -> None:
    subprocess.run(  # noqa: S603, S607 — fixed argv, no shell
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-loop",
            "1",
            "-framerate",
            str(fps),
            "-i",
            str(texture),
            "-t",
            str(seconds),
            "-vf",
            f"crop={WIDTH}:{HEIGHT}:x='n*{speed}':y=0,format=yuv420p",
            "-c:v",
            "libx264",
            "-qp",
            "0",
            str(out),
        ],  # fmt: skip
        check=True,
        timeout=60,
    )


def _render_film(
    clip: Path,
    out: Path,
    seconds: float,
    *,
    transfer: str = "sdr",
    animated: bool = True,
    cards: bool = False,
    effects_off: bool = False,
) -> Path:
    from immich_memories.processing.encoding_plan import HdrTransfer, OutputCodec

    plan = standalone_assembly_encoding_plan(16)
    if transfer != "sdr":
        plan = replace(
            plan,
            codec=OutputCodec.H265,
            encoder="libx265",
            encoder_args=("-preset", "ultrafast", "-crf", "8", "-x265-params", "log-level=error"),
            target_transfer=HdrTransfer(transfer),
            pixel_format="yuv420p10le",
        )
    settings = AssemblySettings(
        encoding_plan=plan,
        transition=TransitionType.CUT,
        auto_resolution=False,
        target_resolution=(WIDTH, HEIGHT),
        normalize_clip_audio=False,
        title_screens=TitleScreenSettings(
            year=2024,
            animated_background=animated,
            title_duration=TITLE_SECONDS,
            show_ending_screen=cards,
            show_month_dividers=cards,
            max_dividers=1,
        ),
    )
    film = out / "film.mp4"
    if effects_off:
        from immich_memories.config import Config
        from immich_memories.generate import GenerationParams
        from immich_memories.generate_soft_look import with_soft_look

        params = GenerationParams(
            clips=[], output_path=film, config=Config(effects={"level": "off"})
        )
        with_soft_look(params, settings)

    clips = [AssemblyClip(path=clip, duration=seconds, date="2024-01-01", asset_id="a")]
    if cards:
        clips.append(AssemblyClip(path=clip, duration=seconds, date="2024-02-01", asset_id="b"))
    VideoAssembler(settings).assemble_with_titles(clips, film)
    if transfer != "sdr":
        assert (
            ffprobe_stream(film)["color_transfer"]
            == {"pq": "smpte2084", "hlg": "arib-std-b67"}[transfer]
        )
    return film


def _gray_frames(film: Path, *filters: str) -> np.ndarray:
    vf = ["-vf", ",".join(filters)] if filters else []
    raw = subprocess.run(  # noqa: S603, S607 — fixed argv, no shell
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(film),
            *vf,
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH)


def _place_on_texture(frame: np.ndarray, texture: np.ndarray) -> float:
    """Where on the texture this frame's background band sits, to a tenth of a pixel."""
    margin = 16
    patch = frame[BAND, margin:-margin].astype(np.float32)
    scores = cv2.matchTemplate(texture[BAND], patch, cv2.TM_CCOEFF_NORMED)[0]
    best = int(np.argmax(scores))
    offset = 0.0
    if 0 < best < len(scores) - 1:
        left, mid, right = scores[best - 1], scores[best], scores[best + 1]
        curve = left - 2 * mid + right
        offset = 0.5 * (left - right) / curve if curve else 0.0
    return best + offset - margin


def _render_pan(
    fps: int,
    out: Path,
    seconds: float,
    *,
    transfer: str = "sdr",
    animated: bool = True,
    cards: bool = False,
) -> tuple[np.ndarray, np.ndarray, Path]:
    """Every frame of a film opening on a pan, the texture it pans across, and the clip."""
    texture_path = out / "texture.png"
    texture = _texture(texture_path, WIDTH + int(seconds * fps) * PAN_PX_PER_FRAME + 64)
    clip = out / "pan.mp4"
    _panning_clip(texture_path, clip, fps, seconds)
    return (
        _gray_frames(
            _render_film(clip, out, seconds, transfer=transfer, animated=animated, cards=cards)
        ),
        texture,
        clip,
    )


def _pan_film(fps: int, out: Path, seconds: float = CLIP_SECONDS) -> tuple[list[float], int]:
    """Each frame's place on the texture, for a film opening on a pan, and the cut frame."""
    frames, texture, _ = _render_pan(fps, out, seconds)
    cut = int(TITLE_SECONDS * fps)  # first frame of the clip itself
    return [_place_on_texture(frames[n], texture) for n in range(cut + fps // 2)], cut


def _slow_motion_place(frame: int, fps: int) -> float:
    """Where the slow-motion curve puts a title frame: 1x on the last source frame."""
    sources = math.ceil(BORROWED_SECONDS * fps)
    last = int(TITLE_SECONDS * fps) - 1
    exponent = last / (sources - 1)
    return (sources - 1) * (frame / last) ** exponent * PAN_PX_PER_FRAME


def _title_renderer(monkeypatch: pytest.MonkeyPatch, *, kernels: bool) -> None:
    """Pin which renderer draws the title, the same on a Mac, Linux CI or a NAS.

    WHY: the renderer follows the GPU probe, so a Mac always took the kernel
    path and Linux CI never did. Kernels: the probe reports a backend and the
    CPU kernel backend counts as one; it runs the same kernels Metal, CUDA and
    Vulkan do. Otherwise: no GPU, so the FFmpeg renderer most NAS run.
    """
    probe = "immich_memories.titles.kernel_backend_probe.gpu_backend"
    if not kernels:
        monkeypatch.setattr(probe, lambda _system: (None, ("no GPU in this test",)))
        return
    if not KERNELS_AVAILABLE:
        pytest.skip("no kernel library wheel for this platform")
    monkeypatch.setattr(probe, lambda _system: ("CPU", ()))
    monkeypatch.setattr(
        "immich_memories.titles.rendering_service._GPU_BACKENDS",
        frozenset({"Metal", "CUDA", "Vulkan", "CPU"}),
    )


@pytest.mark.parametrize("fps", [24, 25, 30, 60])
def test_the_reveal_slows_smoothly_and_reaches_clip_speed_at_the_cut(
    fps: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _title_renderer(monkeypatch, kernels=True)
    # WHY: a busy machine goes over the time budget and plays at real speed instead.
    monkeypatch.setattr("immich_memories.titles.motion_interpolation.BUDGET_SECONDS", math.inf)
    places, cut = _pan_film(fps, tmp_path)

    # The last half-second of the deblur, when the picture is mostly in focus.
    sharpening = range(cut - fps // 2, cut)
    astray = [
        (n, round(places[n] - _slow_motion_place(n, fps), 2))
        for n in sharpening
        if abs(places[n] - _slow_motion_place(n, fps)) > PLACE_TOLERANCE
    ]
    stalls = [n for n in sharpening[1:] if places[n] - places[n - 1] < 0.1 * PAN_PX_PER_FRAME]
    at_the_cut = places[cut] - places[cut - 1]

    assert not astray, f"at {fps} fps these title frames left the slow-motion curve: {astray}"
    assert not stalls, f"at {fps} fps the background stood still on frames {stalls}"
    assert abs(at_the_cut - PAN_PX_PER_FRAME) <= 0.25 * PAN_PX_PER_FRAME, (
        f"at {fps} fps the cut stepped {at_the_cut:.2f} px; the clip pans {PAN_PX_PER_FRAME}"
    )
    assert np.allclose(np.diff(places[cut:]), PAN_PX_PER_FRAME, atol=0.5)


def test_without_interpolation_the_reveal_plays_at_clip_speed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over its budget the opening plays its source frame for frame, never blended."""
    _title_renderer(monkeypatch, kernels=True)
    # WHY: the time budget is the fallback's trigger; zero forces it here.
    monkeypatch.setattr("immich_memories.titles.motion_interpolation.BUDGET_SECONDS", 0.0)
    fps = 30
    places, cut = _pan_film(fps, tmp_path)

    sources = math.ceil(BORROWED_SECONDS * fps)
    steps = [places[n] - places[n - 1] for n in range(cut - (sources - 2), cut + fps // 2)]

    assert np.allclose(steps, PAN_PX_PER_FRAME, atol=0.25 * PAN_PX_PER_FRAME), steps


@pytest.mark.parametrize("transfer", ["sdr", "hlg", "pq"])
def test_the_cpu_plays_the_opening_month_card_and_ending_in_the_finished_film(
    transfer: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IMMICH_FORCE_CPU", "1")
    _title_renderer(monkeypatch, kernels=False)
    fps = 30
    frames, texture, _ = _render_pan(fps, tmp_path, CLIP_SECONDS, transfer=transfer, cards=True)
    cut = int(TITLE_SECONDS * fps)
    places = [_place_on_texture(frame, texture) for frame in frames[cut - 6 : cut + 1]]
    # With or without interpolation the reveal moves forwards and the cut is one pan step.
    steps = np.diff(places)
    assert np.all(steps > 0.1 * PAN_PX_PER_FRAME), places
    assert abs(steps[-1] - PAN_PX_PER_FRAME) < PLACE_TOLERANCE, places

    # The ending keeps the clip moving at its own speed before it slows down.
    from immich_memories.ending_timing import ENDING_SECONDS

    end = len(frames) - round(ENDING_SECONDS * fps)
    steps = np.diff([_place_on_texture(frame, texture) for frame in frames[end - 1 : end + 5]])
    assert np.allclose(steps, PAN_PX_PER_FRAME, atol=PLACE_TOLERANCE), steps

    # A two-second month card on a gradient. Look below the letters during its hold.
    month = cut + int((CLIP_SECONDS - BORROWED_SECONDS) * fps)
    before = frames[month + fps // 2, BAND].mean()
    after = frames[month + 3 * fps // 2, BAND].mean()
    assert abs(before - after) > 2, (before, after)


def _still_shows(title_frame: np.ndarray, clip: Path) -> int:
    """Which frame of the clip a still title shows.

    The still is blurred too hard to place on the sharp texture (that read
    differently on Linux and macOS), so compare it with every clip frame
    blurred the way the still is; normalised correlation ignores its dimming.
    """
    blurred = _gray_frames(clip, "gblur=sigma=30")
    still = title_frame[BAND].astype(np.float32)
    scores = [
        float(cv2.matchTemplate(frame[BAND].astype(np.float32), still, cv2.TM_CCOEFF_NORMED)[0, 0])
        for frame in blurred
    ]
    return int(np.argmax(scores))


@pytest.mark.parametrize(
    ("fps", "clip_seconds"), [(25, CLIP_SECONDS), (60, CLIP_SECONDS), (25, 1.4)]
)
def test_a_still_title_shows_the_frame_before_the_clip_resumes(
    fps: int, clip_seconds: float, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A title with animation switched off holds a blurred still, and the clip carries on from it.

    A clip that can spare half a second lends it to the title and resumes after
    it, so the still is the last lent frame. One too short (1.4 s) lends
    nothing and starts on its first frame, so the still is that frame.
    """
    _title_renderer(monkeypatch, kernels=False)
    frames, texture, clip = _render_pan(fps, tmp_path, clip_seconds, animated=False)
    cut = int(TITLE_SECONDS * fps)
    lent = math.ceil(BORROWED_SECONDS * fps) if clip_seconds > BORROWED_SECONDS + 1.0 else 0

    resumes_at = _place_on_texture(frames[cut], texture) / PAN_PX_PER_FRAME
    shows = _still_shows(frames[cut - 1], clip)

    assert abs(resumes_at - lent) < 0.25, f"the clip resumed at frame {resumes_at:.2f}"
    # Neighbouring frames differ by 8 px under a 30 px blur, so one either way
    # is as close as the still can be told apart; a skip or replay is 12 or more.
    assert abs(shows - max(lent - 1, 0)) <= 1, (
        f"the still shows clip frame {shows}; the clip resumes at frame {lent}"
    )


class _RedrawnMove:
    """Draws a photo's move again at a new length: the same path, over the new time."""

    def __init__(self, texture: Path, folder: Path, fps: int, path_px: float) -> None:
        self.texture, self.folder, self.fps, self.path_px = texture, folder, fps, path_px
        self.drawn: list[float] = []

    def can(self, clip: AssemblyClip) -> bool:
        return clip.is_photo

    def __call__(self, clip: AssemblyClip) -> AssemblyClip:
        self.drawn.append(clip.duration)
        speed = self.path_px / (clip.duration * self.fps)
        out = self.folder / f"redrawn-{len(self.drawn)}.mp4"
        _panning_clip(self.texture, out, self.fps, clip.duration, speed)
        return replace(clip, path=out)


@pytest.mark.parametrize("kernels", [True, False])
def test_a_first_photo_the_beat_redraws_carries_on_from_the_title(
    kernels: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The title plays the first photo's opening, so the beat redraws it before the title.

    A photo whose length the beat changes is drawn again with its move spread over the
    new length. Drawn after the title had borrowed from the old drawing, it played its
    move again from the start at the title's cut: the picture jumped back (#2473).
    """
    _title_renderer(monkeypatch, kernels=kernels)
    fps = 30
    texture_path = tmp_path / "texture.png"
    texture = _texture(texture_path, WIDTH + 2 * int(CLIP_SECONDS * fps) * PAN_PX_PER_FRAME)
    photo = tmp_path / "photo.mp4"
    _panning_clip(texture_path, photo, fps, CLIP_SECONDS)
    after = tmp_path / "after.mp4"
    _panning_clip(texture_path, after, fps, 2.0)
    redraw = _RedrawnMove(texture_path, tmp_path, fps, CLIP_SECONDS * fps * PAN_PX_PER_FRAME)
    # The photo's cut falls at 6.0 s (a 3.5 s title, then 2.5 s of the photo); the beat
    # sits at 6.2 s, so the photo grows by 0.2 s and is drawn again.
    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(16),
        transition=TransitionType.CUT,
        auto_resolution=False,
        target_resolution=(WIDTH, HEIGHT),
        normalize_clip_audio=False,
        title_screens=TitleScreenSettings(
            year=2024,
            title_duration=TITLE_SECONDS,
            show_ending_screen=False,
            show_month_dividers=False,
        ),
        beat_times=tuple(0.2 + 0.5 * k for k in range(20)),
        beat_period=0.5,
        still_lengths=redraw,
    )
    film = tmp_path / "film.mp4"
    VideoAssembler(settings).assemble_with_titles(
        [
            AssemblyClip(path=photo, duration=CLIP_SECONDS, is_photo=True),
            AssemblyClip(path=after, duration=2.0),
        ],
        film,
    )
    frames = _gray_frames(film)
    cut = int(TITLE_SECONDS * fps)

    assert redraw.drawn == [pytest.approx(CLIP_SECONDS + 0.2, abs=1 / fps)]
    speed = CLIP_SECONDS * PAN_PX_PER_FRAME / (CLIP_SECONDS + 0.2)
    resumes_at = _place_on_texture(frames[cut], texture)
    lent = math.ceil(BORROWED_SECONDS * fps)
    assert abs(resumes_at - lent * speed) < 0.5 * speed, (
        f"the photo resumed at {resumes_at:.1f} px; the title lent it {lent * speed:.1f} px"
    )
    steps = np.diff([_place_on_texture(frames[n], texture) for n in range(cut, cut + 10)])
    assert np.allclose(steps, speed, atol=0.25 * speed), steps


@pytest.mark.parametrize("transfer", ["sdr", "hlg", "pq"])
def test_cpu_backgrounds_move_with_effects_off(
    transfer: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from immich_memories.ending_timing import ENDING_SECONDS
    from tests.integration.features.film_probe import grey_frame, luma_difference

    monkeypatch.setenv("IMMICH_FORCE_CPU", "1")
    _title_renderer(monkeypatch, kernels=False)
    fps = 30
    texture, clip = tmp_path / "texture.png", tmp_path / "pan.mp4"
    _texture(texture, WIDTH + int(CLIP_SECONDS * fps) * PAN_PX_PER_FRAME + 64)
    _panning_clip(texture, clip, fps, CLIP_SECONDS)
    film = _render_film(
        clip, tmp_path, CLIP_SECONDS, transfer=transfer, cards=True, effects_off=True
    )
    month = TITLE_SECONDS + CLIP_SECONDS - BORROWED_SECONDS
    ending = float(ffprobe_stream(film)["duration"]) - ENDING_SECONDS
    # One second apart, below the words and past the fade from white.
    for at in (TITLE_SECONDS - 1.1, month + 0.5, ending + 0.1):
        first = grey_frame(film, at, band="iw:ih/5:0:3*ih/4")
        second = grey_frame(film, at + 1, band="iw:ih/5:0:3*ih/4")
        assert luma_difference(first, second) > 2, at
