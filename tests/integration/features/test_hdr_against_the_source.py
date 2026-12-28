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
from tests.ultra_hdr_photo import with_an_index, with_one_gain

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_PHOTO_DAY = the_day_only(lambda picture: picture.hdr)
_VIDEO_DAY = the_day_only(lambda picture: picture.is_video)
_DAISIES = Path(__file__).parents[2] / "fixtures/hdr_samples/ultrahdr_colorful_daisies.jpg"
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


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize("transfer", [PQ, HLG])
def test_an_ultra_hdr_photo_is_as_bright_as_its_gain_map_says(
    transfer: str, tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """The gain is one of light, not of the photo's own values, which have sRGB's curve.
    https://developer.android.com/media/platform/hdr-image-format

    Not covered: no gain at all and the full gain. They are the chart's outer columns, which the
    photo's move takes out of the film."""
    film, middle = _film_of(_CHART, transfer, tmp_path, fake_immich, outbound_trap)

    wanted, seen = _codes_of(_light_of_the_chart()[:, 1:-1], transfer), _dots(film, middle)
    assert np.abs(seen - wanted).max() <= 6, (seen, wanted)


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize("transfer", [PQ, HLG])
def test_an_ultra_hdr_photo_in_wide_colour_keeps_its_colours(
    transfer: str, tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """The same photo in sRGB, and as a Pixel writes it in Display P3, is the same picture."""

    def colours(name: str, *, p3: bool) -> np.ndarray:
        folder = tmp_path / name
        folder.mkdir()
        saved = with_one_gain(_DAISIES, folder / "saved.jpg", p3=p3)
        # A Pixel's index ends its first picture too early.
        photo = with_an_index(saved, folder / "photo.jpg", short_by=60 if p3 else 0)
        film, middle = _film_of(photo, transfer, folder, fake_immich, outbound_trap)
        return frame_at(film, middle).astype(float)

    plain, wide = colours("plain", p3=False), colours("wide", p3=True)
    strength = np.hypot(plain[..., 1] - 512, plain[..., 2] - 512)
    strongest = strength > np.percentile(strength, 80)
    kept = np.hypot(wide[..., 1] - 512, wide[..., 2] - 512)[strongest] / strength[strongest]
    # Taken for sRGB, the strongest colours lose more than a tenth.
    assert np.median(kept) == pytest.approx(1, abs=0.03)


def _film_of(
    photo: Path,
    transfer: str,
    folder: Path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
) -> tuple[Path, float]:
    """A finished film with this photo in it, and the second in the middle of its shot."""
    # With two HLG videos beside it the photo is in an HLG film.
    videos = sorted(p.day for p in CARRIERS if p.is_video and p.day > _PHOTO_DAY)
    until = _PHOTO_DAY if transfer == PQ else videos[1]
    shown = [p for p in CARRIERS if _PHOTO_DAY <= p.day <= until]
    video = folder / "flat.mp4"
    flat_hlg_video(video, 500, 500)
    files = {p.asset_id: video if p.is_video else photo for p in shown if p.is_video or p.hdr}

    with own_immich(folder / "immich", fake_immich) as server, server.serving(files):
        home = home_on(folder / "home", server, outbound_trap.env() | HDR_OUTPUT)
        days = ("--start", _PHOTO_DAY, "--end", until)
        made = render(home, "generate", *days, "--include-photos", "--quiet", "--no-music")
        [shot] = [shot for shot in story_of(home, made.run_id) if shot.day == _PHOTO_DAY]

    assert_hdr(made.film, transfer)
    return made.film, shot.middle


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
    # The encoder can leave a dark dot's edge ragged, and it isn't among them then. The others
    # still say where its row and its column are.
    columns, rows = (_lines(dots[:, axis], apart=facts.height / 20) for axis in (0, 1))
    assert (len(rows), len(columns)) == (len(_GREYS), len(_GAINS) - 2), (rows, columns)
    return np.array(
        [[np.median(frame[y - 8 : y + 9, x - 8 : x + 9]) for x in columns] for y in rows]
    )


def _lines(places: np.ndarray, *, apart: float) -> list[int]:
    """The rows or the columns that these dots stand in."""
    places = np.sort(places)
    groups = np.split(places, np.flatnonzero(np.diff(places) > apart) + 1)
    return [int(np.median(group)) for group in groups]
