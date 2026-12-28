"""One HDR picture in an HDR film and in a standard one, against the picture itself.

The tests of effects compare a film with the same film without the effect, so a fault that both
have doesn't show there. These know from the source alone what is right. White in the picture a
photo keeps, and 75 % in an HLG video, are both 203 nits, the white of titles and paper (ITU-R
BT.2408); the codes follow from the curves of BT.2100.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from tests.e2e.fake_immich import FakeImmichServer, _add_gain_map
from tests.e2e.fake_library import CARRIERS
from tests.features.cli_harness import OutboundTrap, film_facts
from tests.integration.features.cuts import story_of
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    PQ,
    assert_hdr,
    assert_standard,
    film_format,
    flat_hlg_video,
    frame_at,
    light_of,
)
from tests.integration.features.library import one_day, own_immich, render, the_day_only
from tests.integration.features.real_editor import home_on

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_PHOTO_DAY = the_day_only(lambda picture: picture.hdr)
_VIDEO_DAY = the_day_only(lambda picture: picture.is_video)
# A public Ultra HDR photo, black with rows of dots in five greys and a gain for each column.
_CHART = Path(__file__).parents[2] / "fixtures/hdr_samples/gain_mapped-test_chart-gray_51.jpg"
_GREYS = np.array([255, 204, 153, 102, 51]) / 255
_GAINS = np.array([0, 51, 102, 153, 204, 255]) / 255


@contextmanager
def _serving(root: Path, library: FakeImmichServer, day: str, file: Path) -> Iterator:
    """A fake Immich where this file is the one picture of that day's film."""
    [picture] = [picture for picture in CARRIERS if picture.day == day]
    with own_immich(root / "immich", library) as server, server.serving({picture.asset_id: file}):
        yield server


def _lumas(root: Path, server: FakeImmichServer, day: str, env: dict[str, str]) -> tuple:
    """The finished film of a day, and the luma left and right in the middle of its picture."""
    home = home_on(root / "home", server, env)
    made = render(home, *one_day(day, "--no-music"))
    [shot] = story_of(home, made.run_id)
    luma = frame_at(made.film, shot.middle)[..., 0]
    rows, columns = luma.shape
    middle = luma[rows * 2 // 5 : rows * 3 // 5]
    left = middle[:, columns * 3 // 10 : columns * 4 // 10]
    right = middle[:, columns * 6 // 10 : columns * 7 // 10]
    seen = (round(float(np.median(left))), round(float(np.median(right))))
    print(day, made.film.name, film_format(made.film), seen)
    return made.film, *seen


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize(
    ("gain", "hdr", "expected"),
    [
        pytest.param(0, True, 573, id="hdr-203-nits"),
        pytest.param(255, True, 637, id="hdr-406-nits"),
        pytest.param(0, False, 940, id="standard-white"),
        pytest.param(255, False, 940, id="standard-bright-white"),
    ],
)
def test_a_gain_mapped_photo_is_as_bright_as_its_file_says(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap,
    gain: int, hdr: bool, expected: int,
):  # fmt: skip
    """The gain map goes up to twice the light. A standard film shows the picture without it."""
    card = tmp_path / "card.jpg"
    Image.new("RGB", (1600, 1200), "white").save(card, quality=95)
    _add_gain_map(card, gain)
    env = outbound_trap.env() | (HDR_OUTPUT if hdr else {})

    with _serving(tmp_path, fake_immich, _PHOTO_DAY, card) as server:
        film, left, right = _lumas(tmp_path, server, _PHOTO_DAY, env)

    if hdr:
        assert_hdr(film, PQ)
    else:
        assert_standard(film)
    # 8 of 1024 codes are 2 of 256.
    within = 4 if hdr else 8
    assert max(abs(left - expected), abs(right - expected)) <= within, (left, right)


@pytest.mark.feature("hdr.effects")
def test_an_hlg_video_keeps_its_codes_in_an_hdr_film(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    video = tmp_path / "flat.mp4"
    flat_hlg_video(video, 721, 397)

    with _serving(tmp_path, fake_immich, _VIDEO_DAY, video) as server:
        env = outbound_trap.env() | HDR_OUTPUT
        film, left, right = _lumas(tmp_path, server, _VIDEO_DAY, env)

    assert_hdr(film, HLG)
    assert max(abs(left - 721), abs(right - 397)) <= 4, (left, right)


@pytest.mark.feature("hdr.effects")
def test_an_hlg_video_is_as_bright_in_a_standard_film_as_its_curve_says(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """HLG is made to suit any screen. On one of 100 nits its light goes through a gamma of 0.846
    (BT.2100), then onto sRGB's scale, as photos have: 149 and 83 for these, of 16 to 235."""
    video = tmp_path / "flat.mp4"
    flat_hlg_video(video, 721, 397)

    with _serving(tmp_path, fake_immich, _VIDEO_DAY, video) as server:
        film, left, right = _lumas(tmp_path, server, _VIDEO_DAY, outbound_trap.env())

    assert_standard(film)
    # In codes of 1024, four to one of 256.
    assert max(abs(left - 149 * 4), abs(right - 83 * 4)) <= 3 * 4, (left, right)


# WHY: known fault. The app doesn't read how strong the gain is and allows twice the light at most,
# where these photos ask for up to six times, so their highlights are lost. It also takes the gain
# of the photo's own values instead of its light. It turns red once mended.
@pytest.mark.xfail(strict=True, raises=AssertionError, reason="#3461")
@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize("transfer", [PQ, HLG])
def test_an_ultra_hdr_photo_is_as_bright_as_its_gain_map_says(
    transfer: str, tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """The gain is one of light, not of the photo's own values, which have sRGB's curve.
    https://developer.android.com/media/platform/hdr-image-format

    Not covered: no gain at all and the full gain. They are the chart's outer columns, which the
    photo's move takes out of the film."""
    # With two HLG videos beside it the photo is in an HLG film.
    videos = sorted(p.day for p in CARRIERS if p.is_video and p.day > _PHOTO_DAY)
    until = _PHOTO_DAY if transfer == PQ else videos[1]
    shown = [p for p in CARRIERS if _PHOTO_DAY <= p.day <= until]
    video = tmp_path / "flat.mp4"
    flat_hlg_video(video, 500, 500)
    files = {p.asset_id: video if p.is_video else _CHART for p in shown if p.is_video or p.hdr}

    with own_immich(tmp_path / "immich", fake_immich) as server, server.serving(files):
        home = home_on(tmp_path / "home", server, outbound_trap.env() | HDR_OUTPUT)
        days = ("--start", _PHOTO_DAY, "--end", until)
        made = render(home, "generate", *days, "--include-photos", "--quiet", "--no-music")
        [shot] = [shot for shot in story_of(home, made.run_id) if shot.day == _PHOTO_DAY]

    assert_hdr(made.film, transfer)
    light = _light_of_the_chart()[:, 1:-1]
    wanted, seen = _codes_of(light, transfer), _dots(made.film, shot.middle)
    # Above 800 nits the film may roll a highlight off.
    judged = light < 800 / 203
    assert np.abs(seen - wanted)[judged].max() <= 6, (seen, wanted)


def _light_of_the_chart() -> np.ndarray:
    """The light its own file asks for in each dot, 1 being white, by the format's formula.

    The numbers are read here, not with the app's reader, which is part of what is tested."""
    file = _CHART.read_bytes()
    lowest, highest, gamma, below, above = (
        float(re.search(rf'hdrgm:{name}="([^"]+)"'.encode(), file)[1])
        for name in ("GainMapMin", "GainMapMax", "Gamma", "OffsetSDR", "OffsetHDR")
    )
    linear = np.where(_GREYS <= 0.04045, _GREYS / 12.92, ((_GREYS + 0.055) / 1.055) ** 2.4)
    doubles = lowest + (highest - lowest) * _GAINS ** (1 / gamma)
    return (linear[:, None] + below) * 2**doubles - above


def _codes_of(light: np.ndarray, transfer: str) -> np.ndarray:
    """The luma of greys with this much light, 1 being the white of 203 nits."""
    luma = np.arange(64, 941)
    greys = np.stack([luma, np.full_like(luma, 512), np.full_like(luma, 512)], axis=-1)
    return np.interp(light, light_of(greys, transfer), luma).round()


def _dots(film: Path, second: float) -> np.ndarray:
    """The luma in the middle of the chart's dots, its outer columns left out."""
    facts = film_facts(film)
    command = ["ffmpeg", "-v", "error", "-ss", f"{second:.3f}", "-i", str(film), "-frames:v", "1"]
    command += ["-pix_fmt", "yuv420p10le", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout  # noqa: S603
    frame = np.frombuffer(raw, "<u2")[: facts.width * facts.height].reshape(facts.height, -1)
    _, _, boxes, middles = cv2.connectedComponentsWithStats((frame > 64 + 40).astype(np.uint8))
    wide, high = boxes[:, cv2.CC_STAT_WIDTH], boxes[:, cv2.CC_STAT_HEIGHT]
    # A dot is 80 of the chart's 600 pixels across. The photo grows, so its outer columns are cut
    # and run into the blur beside them: only the ones between are whole all through the shot.
    dot = (wide > facts.height / 10) & (wide < facts.height / 4)
    # One that is higher than wide is cut at its side; the top row may be cut above.
    dots = middles[dot & (high > 0.6 * wide) & (high < 1.04 * wide)]
    whole = len(_GAINS) - 2
    if len(dots) != len(_GREYS) * whole:
        # Not an assertion: the known fault is about how light the dots are.
        raise ValueError(f"{len(dots)} dots of the chart are in the film")
    rows = dots[np.argsort(dots[:, 1])].reshape(len(_GREYS), whole, 2)
    return np.array(
        [
            [
                np.median(frame[int(y) - 8 : int(y) + 9, int(x) - 8 : int(x) + 9])
                for x, y in row[np.argsort(row[:, 0])]
            ]
            for row in rows
        ]
    )
