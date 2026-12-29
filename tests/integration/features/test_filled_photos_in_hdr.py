"""A photo that fills the screen has the light and the colours of its file, in every kind of film.

The photo is square and striped from top to bottom: each colour once as it is and once with twice
the light, by its gain map. So wherever the film crops it, every stripe is there to be read. What a
stripe has to look like is worked out here from its sRGB values (in an HDR film BT.2020 colours at
203 nits for white, BT.2408; the curves of BT.2100), and so are the light bands round a photo whose
two faces are further apart than the screen is high. A standard film shows a photo as its file does
without the gain map.
"""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from immich_memories.processing.join_canvas import lifted
from tests.e2e.fake_immich import FakeImmichServer, _add_gain_map
from tests.e2e.fake_library import CARRIERS
from tests.features.cli_harness import OutboundTrap, film_facts
from tests.integration.features.cuts import story_of
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    PQ,
    STANDARD,
    assert_hdr,
    assert_standard,
    flat_hlg_video,
)
from tests.integration.features.library import own_immich, render, the_day_only
from tests.integration.features.real_editor import home_on

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_COLOURS = np.array([(255, 255, 255), (190, 70, 60), (70, 150, 80), (80, 110, 200)])
_STRIPES = 2 * len(_COLOURS)
# Cropped to fill a wide screen it keeps 0.56 of its height: both heads of `_FACES` with their hair.
_SIZE = (1800, 1800)
_PHOTO_DAY = the_day_only(lambda picture: picture.hdr)
# How wide one is, as a share of the photo.
_STRIPE = 0.7 * 0.8 / _STRIPES
_BANDED = (70, 110, 150)
# From the top of one face to the bottom of the other, as the library has them on this photo. Cropped
# to fill a wide screen, an upright photo of 9 by 16 keeps 0.32 of its height.
_FACES = (0.2262, 0.6335)
# A standard film has 8 bits, so a step there is four of these.
_WITHIN = {PQ: 6, HLG: 6, STANDARD: 8}
_TO_2020 = np.array(
    [[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.0880, 0.8956]]
)  # fmt: skip


@pytest.mark.feature("render.photo-framing")
@pytest.mark.parametrize("transfer", [PQ, HLG, STANDARD])
def test_a_photo_that_fills_the_screen_keeps_its_light_and_colours(
    transfer: str, tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    photo, video = tmp_path / "stripes.jpg", tmp_path / "flat.mp4"
    _striped_photo(photo)
    flat_hlg_video(video, 500, 500)
    # With two HLG videos beside it the photo is in an HLG film.
    videos = sorted(p.day for p in CARRIERS if p.is_video and p.day > _PHOTO_DAY)
    until = videos[1] if transfer == HLG else _PHOTO_DAY
    shown = [p for p in CARRIERS if _PHOTO_DAY <= p.day <= until]
    files = {p.asset_id: video if p.is_video else photo for p in shown if p.is_video or p.hdr}
    env = {"IMMICH_MEMORIES_EFFECTS__ENABLED": "true"}
    env |= {} if transfer == STANDARD else HDR_OUTPUT

    where = (tmp_path, fake_immich, env | outbound_trap.env(), until)
    wide, filled = _stripes(*_film(where, "filled", files, transfer))
    assert wide >= _STRIPE, "the photo doesn't fill the screen"
    light = np.repeat(_linear(_COLOURS / 255), 2, axis=0)
    # The photo says nothing about its gain map, so Ultra HDR's own defaults hold: 1/64 is added
    # before the gain and taken off after it, up to twice white.
    if transfer != STANDARD:
        light[1::2] = np.minimum((light[1::2] + 1 / 64) * 2 - 1 / 64, 2)
    # In an HDR film colours with a gain are too bright, cropped or whole; white with one is right.
    told = list(range(_STRIPES)) if transfer == STANDARD else [0, 1, 2, 4, 6]
    assert np.abs(filled - _codes(light, transfer))[told].max() <= _WITHIN[transfer], filled

    apart = tmp_path / "apart.jpg"
    _photo_with_faces_apart(apart)
    files = {asset: apart if path == photo else path for asset, path in files.items()}
    frame = _frame(*_film(where, "bands", files, transfer))
    # A line at the forehead of the one and one at the chin of the other: nobody is cut.
    middle = np.median(frame[0][:, frame.shape[2] // 2 - 20 : frame.shape[2] // 2 + 20], axis=1)
    lines = np.diff((middle > np.median(middle) + 100).astype(int))
    assert (lines == 1).sum() == 2, "a face is cut to fill the screen"
    # Told by the app's own rule for the bands: what they are in this film is asked here.
    band = _linear(lifted(np.full((1, 1, 3), _BANDED, np.float32) / 255)[0].astype(float))
    for part in (frame[:, :, :100], frame[:, :, -100:]):
        shown = np.median(part, axis=(1, 2))
        assert np.abs(shown - _codes(band, transfer)[0]).max() <= _WITHIN[transfer], (shown, band)


def _film(where, name: str, files: dict[str, Path], transfer: str):
    """The app's film of the photo's days, and when the photo is in the middle of its shot."""
    folder, library, env, until = where
    with own_immich(folder / f"immich-{name}", library) as server, server.serving(files):
        home = home_on(folder / name, server, env)
        days = ("--start", _PHOTO_DAY, "--end", until, "--orientation", "landscape")
        made = render(home, "generate", *days, "--include-photos", "--quiet", "--no-music")
        [shot] = [shot for shot in story_of(home, made.run_id) if shot.day == _PHOTO_DAY]
    assert_standard(made.film) if transfer == STANDARD else assert_hdr(made.film, transfer)
    return made.film, shot.middle


def _photo_with_faces_apart(path: Path) -> None:
    """One colour, with a short white line just inside each end of what the faces take."""
    wide, high = 1350, 2400
    picture = np.full((high, wide, 3), _BANDED, np.uint8)
    for at in (_FACES[0] + 0.012, _FACES[1] - 0.012):
        picture[round(at * high) - 5 : round(at * high) + 5, wide * 4 // 10 : wide * 6 // 10] = 255
    Image.fromarray(picture).save(path, quality=95)
    _add_gain_map(path, even=0)


def _striped_photo(path: Path) -> None:
    """Stripes from top to bottom on black, each second one with twice the light."""
    wide, high = _SIZE
    picture, gain = np.zeros((high, wide, 3), np.uint8), np.zeros((high // 4, wide // 4), np.uint8)
    step = 0.7 * wide / _STRIPES
    for n in range(_STRIPES):
        left = 0.15 * wide + n * step
        picture[:, round(left) : round(left + 0.8 * step)] = _COLOURS[n // 2]
        if n % 2:
            gain[:, round((left - 0.1 * step) / 4) : round((left + 0.9 * step) / 4)] = 255
    primary, second = io.BytesIO(), io.BytesIO()
    Image.fromarray(picture).save(
        primary, "JPEG", quality=95, subsampling=0, comment=b"hdrgm:Version=1.0"
    )
    Image.fromarray(gain).save(second, "JPEG", quality=95)
    path.write_bytes(primary.getvalue() + second.getvalue())


def _stripes(film: Path, second: float) -> tuple[float, np.ndarray]:
    """How wide a stripe is on the screen, as a share of it, and the Y, Cb and Cr of each."""
    frame = _frame(film, second)
    _, high, wide = frame.shape
    row = np.median(frame[:, high // 2 - 8 : high // 2 + 9], axis=1)
    lit = np.concatenate([[0], (row[0] > 64 + 60).astype(int), [0]])
    edges = np.flatnonzero(np.diff(lit)).reshape(-1, 2)
    found = [(a, b) for a, b in edges if b - a > wide / 100]
    assert len(found) == _STRIPES, f"{len(found)} stripes of the photo are in the film"
    codes = [np.median(row[:, a + (b - a) // 4 : b - (b - a) // 4], axis=1) for a, b in found]
    return float(np.median([b - a for a, b in found])) / wide, np.array(codes)


def _frame(film: Path, second: float) -> np.ndarray:
    facts = film_facts(film)
    command = ["ffmpeg", "-v", "error", "-ss", f"{second:.3f}", "-i", str(film), "-frames:v", "1"]
    command += ["-pix_fmt", "yuv444p10le", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout  # noqa: S603
    return np.frombuffer(raw, "<u2").reshape(3, facts.height, facts.width).astype(int)


def _linear(srgb: np.ndarray) -> np.ndarray:
    return np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)


def _codes(linear: np.ndarray, transfer: str) -> np.ndarray:
    """The Y, Cb and Cr of linear sRGB light in a film, on a scale of 10 bits."""
    if transfer == STANDARD:
        red, blue = 0.2126, 0.0722
        values = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)
    else:
        red, blue = 0.2627, 0.0593
        light = linear @ _TO_2020.T
        values = _pq(light) if transfer == PQ else _hlg(light)
    luma = values @ [red, 1 - red - blue, blue]
    cb = (values[:, 2] - luma) / (2 * (1 - blue))
    cr = (values[:, 0] - luma) / (2 * (1 - red))
    return np.stack([64 + 876 * luma, 512 + 896 * cb, 512 + 896 * cr], axis=1)


def _pq(light: np.ndarray) -> np.ndarray:
    power = (light * 203 / 10_000) ** (2610 / 16384)
    return ((3424 / 4096 + 2413 / 128 * power) / (1 + 2392 / 128 * power)) ** (2523 / 32)


def _hlg(light: np.ndarray) -> np.ndarray:
    """On a screen of 1,000 nits, whose gamma of 1.2 is taken back out first."""
    shown = light * 203 / 1000
    scene = shown * (shown @ [0.2627, 0.6780, 0.0593])[:, None] ** (1 / 1.2 - 1)
    curve = 0.17883277 * np.log(np.maximum(12 * scene - 0.28466892, 1e-9)) + 0.55991073
    return np.where(scene <= 1 / 12, np.sqrt(3 * scene), curve)
