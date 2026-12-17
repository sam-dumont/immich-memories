"""How much of the frame each shipped layout gives the picture itself, sharp.

A shot is always one picture on the canvas. Of the same shape as the canvas it fills
it. Of the other shape it sits whole between bands: its own blur (`blur`, the default)
or black (`fit`), and a 9:16 picture on a 16:9 canvas is then 31.6 % of the frame. A
photo with faces can fill the frame instead, cut around them (`crop`, and `auto` for
a photo with faces); a video never is.

The source is a checkerboard, so the picture is where the frame has hard edges; a
blurred or black band has none. Videos go through the real decoder and FFmpeg, photos
through the real still renderer.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from immich_memories.analysis.facts.framing_target import PictureFaces
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.config.models.render import video_fill
from immich_memories.photos.ken_burns_moves import FilmSubject
from immich_memories.photos.photo_looks import framed_still, prepared_box
from immich_memories.photos.renderer import ken_burns_frames, ken_burns_layers
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.streaming_frame_decoder import make_decoder

LANDSCAPE = (160, 90)
PORTRAIT = (90, 160)
OTHER_SHAPE = (9 / 16) / (16 / 9)  # 0.316
CHECKER = 8
FACE = FaceBox(0.46, 0.40, 0.54, 0.50, named=True, person_id="kid")


def _sharp_share(frame: np.ndarray) -> float:
    """The share of the frame within one checker square of a hard edge."""
    gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
    gray = gray.astype(np.int16)
    edges = np.zeros(gray.shape, dtype=np.uint8)
    edges[:, 1:] |= (np.abs(np.diff(gray, axis=1)) > 60).astype(np.uint8)
    edges[1:, :] |= (np.abs(np.diff(gray, axis=0)) > 60).astype(np.uint8)
    near = cv2.dilate(edges, np.ones((CHECKER + 1, CHECKER + 1), np.uint8))
    return float(near.mean())


def _checker(size: tuple[int, int]) -> np.ndarray:
    w, h = size
    ys, xs = np.mgrid[0:h, 0:w]
    squares = ((xs // CHECKER + ys // CHECKER) % 2).astype(np.uint8) * 200 + 30
    return np.repeat(squares[:, :, None], 3, axis=2)


def _video(tmp_path: Path, size: tuple[int, int]) -> Path:
    w, h = size
    path = tmp_path / f"checker_{w}x{h}.mp4"
    lum = f"if(mod(floor(X/{CHECKER})+floor(Y/{CHECKER}),2),230,30)"
    subprocess.run(  # noqa: S603, S607 - a checkerboard clip to decode
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"nullsrc=s={w}x{h}:r=30:d=0.2,geq=lum='{lum}':cb=128:cr=128",
            "-c:v",
            "libx264",
            "-crf",
            "1",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    return path


def _video_frame(path: Path, canvas: tuple[int, int], look: str) -> np.ndarray:
    clip = AssemblyClip(path=path, duration=0.2)
    decoder = make_decoder(clip, 0, *canvas, 30, scale_mode=video_fill(look))
    return next(iter(decoder)).copy()


def _photo_frame(source: tuple[int, int], canvas: tuple[int, int], look: str) -> np.ndarray:
    # Decoded into the box the photo pipeline decodes it into for this look.
    box = prepared_box(look, canvas, has_faces=True)
    scale = min(box[0] / source[0], box[1] / source[1])
    size = (round(source[0] * scale), round(source[1] * scale))
    faces = PictureFaces((FACE,), frozenset({"kid"}))
    still = framed_still(
        "a-still", _checker(size), faces, FilmSubject.PERSON, canvas, look, fps=10, duration=1.0
    )
    layers = ken_burns_layers(still.pixels, *canvas, still.params, scale_mode=still.fill)
    return next(iter(ken_burns_frames(layers, still.params)))


CASES = [
    # (source, canvas, sharp share of the frame when the shapes differ)
    (LANDSCAPE, LANDSCAPE, 1.0),
    (PORTRAIT, PORTRAIT, 1.0),
    (PORTRAIT, LANDSCAPE, OTHER_SHAPE),
    (LANDSCAPE, PORTRAIT, OTHER_SHAPE),
]


@pytest.mark.parametrize("source, canvas, share", CASES)
@pytest.mark.parametrize("look", ["blur", "fit", "crop", "auto"])
def test_a_video_fills_its_own_shape_and_sits_between_bands_on_the_other(
    tmp_path, source, canvas, share, look
):
    frame = _video_frame(_video(tmp_path, source), canvas, look)
    # Videos are never cropped: crop and auto keep the blur bands.
    assert _sharp_share(frame) == pytest.approx(share, abs=0.06)


@pytest.mark.parametrize("source, canvas, share", CASES)
@pytest.mark.parametrize("look", ["blur", "fit"])
def test_a_photo_fills_its_own_shape_and_sits_between_bands_on_the_other(
    source, canvas, share, look
):
    frame = _photo_frame(source, canvas, look)
    assert _sharp_share(frame) == pytest.approx(share, abs=0.06)


@pytest.mark.parametrize("source, canvas, _share", CASES)
@pytest.mark.parametrize("look", ["crop", "auto"])
def test_a_photo_with_faces_fills_the_frame_whatever_its_shape(source, canvas, _share, look):
    assert _sharp_share(_photo_frame(source, canvas, look)) == pytest.approx(1.0, abs=0.03)


def test_the_bands_are_black_under_fit_and_the_pictures_own_blur_under_blur(tmp_path):
    video = _video(tmp_path, PORTRAIT)
    for frame in (_video_frame(video, LANDSCAPE, "fit"), _photo_frame(PORTRAIT, LANDSCAPE, "fit")):
        assert frame[:, :20].max() <= 20
    for frame in (
        _video_frame(video, LANDSCAPE, "blur"),
        _photo_frame(PORTRAIT, LANDSCAPE, "blur"),
    ):
        assert frame[:, :20].mean() > 60
