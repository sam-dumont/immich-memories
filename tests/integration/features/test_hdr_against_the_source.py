"""One HDR picture in an HDR film and in a standard one, against the picture itself.

The tests of effects compare a film with the same film without the effect, so a fault that both
have doesn't show there. These know from the source alone what is right. White in the picture a
photo keeps, and 75 % in an HLG video, are both 203 nits, the white of titles and paper (ITU-R
BT.2408); the codes follow from the curves of BT.2100.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from tests.e2e.fake_immich import FakeImmichServer, _add_gain_map
from tests.e2e.fake_library import CARRIERS
from tests.features.cli_harness import OutboundTrap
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
)
from tests.integration.features.library import one_day, own_immich, render, the_day_only
from tests.integration.features.real_editor import home_on

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

# WHY: known fault. HDR sources come out too dark in standard films; it turns red once mended.
_TOO_DARK = pytest.mark.xfail(strict=True, raises=AssertionError, reason="#3445")
_PHOTO_DAY = the_day_only(lambda picture: picture.hdr)
_VIDEO_DAY = the_day_only(lambda picture: picture.is_video)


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
        pytest.param(0, False, 940, id="standard-white", marks=_TOO_DARK),
        pytest.param(255, False, 940, id="standard-bright-white", marks=_TOO_DARK),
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
@_TOO_DARK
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
