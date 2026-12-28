"""One HDR picture in an HDR film and in a standard one, against the picture itself.

The tests of effects compare a film with the same film without the effect, so a fault that both
have doesn't show there. These know from the source alone what is right. White in the picture a
photo keeps, and 75 % in an HLG video, are both 203 nits, the white of titles and paper (ITU-R
BT.2408); the codes follow from the curves of BT.2100.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from tests.e2e.fake_immich import FakeImmichServer, _add_gain_map
from tests.e2e.fake_library import CARRIERS
from tests.features.cli_harness import OutboundTrap, UserHome, film_facts
from tests.integration.features.cuts import story_of
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    PQ,
    STANDARD,
    Colour,
    assert_hdr,
    assert_standard,
    film_format,
    flat_hlg_video,
    flat_pq_video,
    frame_at,
    light_of,
)
from tests.integration.features.library import one_day, own_immich, render, the_day_only
from tests.integration.features.real_editor import home_on
from tests.iphone_photo import HEADROOM, iphone_photo
from tests.ultra_hdr_photo import with_an_index, with_one_gain

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_PHOTO_DAY = the_day_only(lambda picture: picture.hdr)
_VIDEO_DAY = the_day_only(lambda picture: picture.is_video)
_DAISIES = Path(__file__).parents[2] / "fixtures/hdr_samples/ultrahdr_colorful_daisies.jpg"
# A public Ultra HDR photo, black with rows of dots in five greys and a gain for each column.
_CHART = Path(__file__).parents[2] / "fixtures/hdr_samples/gain_mapped-test_chart-gray_51.jpg"
_GREYS = np.array([255, 204, 153, 102, 51]) / 255
_GAINS = np.array([0, 51, 102, 153, 204, 255]) / 255

# An iPhone photo's four patches in Display P3, and how much of its headroom each gets, of 255.
_IPHONE = [((255, 255, 255), 255), ((128, 128, 128), 128), ((40, 40, 40), 0), ((200, 90, 40), 90)]
# Greys of 1000, 203 and 20 nits, and a red of 57 at most, in the codes of an HDR10 video.
_HDR10 = ((723, 512, 512), (573, 512, 512), (377, 512, 512), (405, 463, 551))


@contextmanager
def _serving(root: Path, library: FakeImmichServer, day: str, file: Path) -> Iterator:
    """A fake Immich where this file is the one picture of that day's film."""
    [picture] = [picture for picture in CARRIERS if picture.day == day]
    with own_immich(root / "immich", library) as server, server.serving({picture.asset_id: file}):
        yield server


def _lumas(root: Path, server: FakeImmichServer, day: str, env: dict[str, str]) -> tuple:
    """The finished film of a day, and the luma left and right in the middle of its picture."""
    home = home_on(root / "home", server, env)
    film, second = _one_picture(home, day)
    luma = frame_at(film, second)[..., 0]
    rows, columns = luma.shape
    middle = luma[rows * 2 // 5 : rows * 3 // 5]
    left = middle[:, columns * 3 // 10 : columns * 4 // 10]
    right = middle[:, columns * 6 // 10 : columns * 7 // 10]
    seen = (round(float(np.median(left))), round(float(np.median(right))))
    print(day, film.name, film_format(film), seen)
    return film, *seen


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


@pytest.mark.feature("hdr.effects")
@pytest.mark.parametrize("transfer", [PQ, HLG, STANDARD])
def test_an_iphone_photo_has_the_light_and_the_colours_its_file_asks_for(
    transfer: str, tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """A HEIC with Apple's own gain map. A standard film shows the picture without it."""
    picture, gain_map = Image.new("RGB", (1216, 896)), Image.new("L", (304, 224))
    for number, (colour, gain) in enumerate(_IPHONE):
        left, top = number % 2, number // 2
        picture.paste(colour, (608 * left, 448 * top, 608 * left + 608, 448 * top + 448))
        gain_map.paste(gain, (152 * left, 112 * top, 152 * left + 152, 112 * top + 112))
    photo = iphone_photo(tmp_path / "photo.heic", picture, gain_map)

    if transfer == STANDARD:
        with _serving(tmp_path, fake_immich, _PHOTO_DAY, photo) as server:
            home = home_on(tmp_path / "home", server, outbound_trap.env())
            film, middle = _one_picture(home, _PHOTO_DAY)
        assert_standard(film)
    else:
        film, middle = _film_of(photo, transfer, tmp_path, fake_immich, outbound_trap)

    wanted = [_iphone_codes(colour, gain, transfer) for colour, gain in _IPHONE]
    _assert_patches(film, middle, wanted, within=12 if transfer == STANDARD else 6)


@pytest.mark.feature("hdr.effects")
def test_an_hdr10_video_keeps_its_codes_in_an_hdr_film(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    video = tmp_path / "hdr10.mp4"
    flat_pq_video(video, _HDR10)

    with _serving(tmp_path, fake_immich, _VIDEO_DAY, video) as server:
        home = home_on(tmp_path / "home", server, outbound_trap.env() | HDR_OUTPUT)
        film, middle = _one_picture(home, _VIDEO_DAY)

    assert_hdr(film, PQ)
    _assert_patches(film, middle, _HDR10, within=4)


@pytest.mark.feature("hdr.effects")
def test_an_hdr10_video_has_its_light_and_colours_in_a_standard_film(
    tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    """PQ says how many nits it means. BT.2390 leaves the dark grey and the red alone, puts 1000
    nits where 203 would be white, and 203 at 851 of 1024 on sRGB's curve."""
    video = tmp_path / "hdr10.mp4"
    flat_pq_video(video, _HDR10)

    with _serving(tmp_path, fake_immich, _VIDEO_DAY, video) as server:
        home = home_on(tmp_path / "home", server, outbound_trap.env())
        film, middle = _one_picture(home, _VIDEO_DAY)

    assert_standard(film)
    wanted = ((940, 512, 512), (851, 512, 512), (368, 512, 512), (416, 409, 659))
    # The app's curve stays within 4 of the 219 steps of BT.2390's, which are 16 of these codes.
    _assert_patches(film, middle, wanted, within=16)


def _one_picture(home: UserHome, day: str) -> tuple[Path, float]:
    """The finished film of a day, and the second in the middle of its picture."""
    made = render(home, *one_day(day, "--no-music"))
    [shot] = story_of(home, made.run_id)
    return made.film, shot.middle


def _assert_patches(film: Path, second: float, wanted: Sequence[Colour], *, within: int) -> None:
    """The four colours round the middle of a frame, two above and two below, are these."""
    frame = frame_at(film, second)
    rows, columns = (size * 2 // 5 for size in frame.shape[:2])
    seen = [
        tuple(round(float(np.median(frame[y - 2 : y + 3, x - 2 : x + 3, n]))) for n in range(3))
        for y in (rows, -rows)
        for x in (columns, -columns)
    ]
    print(film_format(film)["color_transfer"], "seen", seen, "wanted", list(wanted))
    assert np.abs(np.subtract(seen, wanted)).max() <= within, (seen, wanted)


def _iphone_codes(colour: Colour, gain: int, transfer: str) -> Colour:
    """What a patch of an iPhone photo is in a film, by Apple's formula: its light times one more
    than the headroom's rest, as far as the gain goes, both on sRGB's curve.
    https://developer.apple.com/documentation/appkit/applying-apple-hdr-effect-to-your-photos"""

    def linear(codes: Sequence[int]) -> np.ndarray:
        code = np.array(codes) / 255
        return np.where(code <= 0.04045, code / 12.92, ((code + 0.055) / 1.055) ** 2.4)

    # From Display P3 to BT.709, and from there to BT.2020 (BT.2087).
    light = [[1.2249, -0.2249, 0], [-0.0420, 1.0420, 0], [-0.0197, -0.0786, 1.0983]] @ linear(
        colour
    )
    red, blue = 0.2126, 0.0722
    if transfer == STANDARD:
        rgb = np.where(light <= 0.0031308, 12.92 * light, 1.055 * light ** (1 / 2.4) - 0.055)
    else:
        red, blue = 0.2627, 0.0593
        wide = [[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.0880, 0.8956]]
        light = wide @ light * (1 + (HEADROOM - 1) * float(linear([gain])[0])) * 203
        rgb = _pq(light) if transfer == PQ else _hlg(light)
    luma = red * rgb[0] + (1 - red - blue) * rgb[1] + blue * rgb[2]
    differences = (rgb[2] - luma) / (1 - blue) / 2, (rgb[0] - luma) / (1 - red) / 2
    return (round(64 + 876 * luma), *(round(512 + 896 * one) for one in differences))


def _pq(nits: np.ndarray) -> np.ndarray:
    """BT.2100's PQ signal for this light."""
    power = (nits / 10_000) ** (2610 / 16384)
    return ((3424 / 4096 + 2413 / 128 * power) / (1 + 2392 / 128 * power)) ** (2523 / 32)


def _hlg(nits: np.ndarray) -> np.ndarray:
    """BT.2100's HLG signal that a screen of 1000 nits shows as this light. Lighter than that it
    goes over 1, for a screen that can show more."""
    shown = nits / 1000
    scene = shown * (shown @ [0.2627, 0.6780, 0.0593]) ** (1 / 1.2 - 1)
    curve = 0.17883277 * np.log(np.maximum(12 * scene - 0.28466892, 1e-9)) + 0.55991073
    return np.where(scene <= 1 / 12, np.sqrt(3 * scene), curve)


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
