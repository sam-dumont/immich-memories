"""What a photo is about stays on the screen beside its people, in every kind of film.

An upright photo in a wide film shows two people and, well below them, a table: something orange on
an even blue. A crop for the faces alone ends above it. In the finished film the table has to be
there, in its own light, with both faces whole. The photo's slow zoom goes to the faces, so in the
middle of the shot a strip of the table may already be past the edge.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from tests.e2e.fake_immich import FakeImmichServer, _add_gain_map
from tests.e2e.fake_library import CARRIERS
from tests.features.cli_harness import _SCRIPTED_SELECTION, OutboundTrap, films_under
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
from tests.integration.features.library import RenderedRun, own_immich
from tests.integration.features.real_editor import home_on, run
from tests.integration.features.test_filled_photos_in_hdr import (
    _BANDED,
    _FACES,
    _PHOTO_DAY,
    _WITHIN,
    _codes,
    _frame,
    _linear,
)
from tests.integration.features.test_heads_in_a_film import _ENCODER

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")

_WIDE, _HIGH = 1350, 2400
_ORANGE, _WHITE = (200, 120, 40), (255, 255, 255)
# The table, as shares of the photo: left, top, right, bottom.
_TABLE = (0.3, 0.76, 0.7, 0.82)


@pytest.mark.feature("render.photo-framing")
@pytest.mark.parametrize("transfer", [PQ, HLG, STANDARD])
def test_what_a_photo_is_about_stays_in_the_film(
    transfer: str, tmp_path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
):
    photo, video = tmp_path / "table.jpg", tmp_path / "flat.mp4"
    _photo_of_a_table(photo)
    flat_hlg_video(video, 500, 500)
    # With two HLG videos beside it the photo is in an HLG film.
    videos = sorted(p.day for p in CARRIERS if p.is_video and p.day > _PHOTO_DAY)
    until = videos[1] if transfer == HLG else _PHOTO_DAY
    shown = [p for p in CARRIERS if _PHOTO_DAY <= p.day <= until]
    files = {p.asset_id: video if p.is_video else photo for p in shown if p.is_video or p.hdr}
    env = {"IMMICH_MEMORIES_EFFECTS__ENABLED": "true", "FEATURE_SQUARES": str(tmp_path / "read")}
    env |= {} if transfer == STANDARD else HDR_OUTPUT

    with own_immich(tmp_path / "immich", fake_immich) as server, server.serving(files):
        # The picture model reads the preview, which has to show the same photo.
        server._thumbnail_paths = server._thumbnail_paths | {
            asset: path for asset, path in files.items() if path == photo
        }
        home = home_on(tmp_path / "home", server, env | outbound_trap.env())
        days = ("--start", _PHOTO_DAY, "--end", until, "--orientation", "landscape")
        asked = ("generate", *days, "--include-photos", "--quiet", "--no-music")
        result = run(home, *asked, child=_ENCODER + _SCRIPTED_SELECTION)
        assert result.returncode == 0, result.explain()
        [film] = films_under(home.videos)
        story = story_of(home, RenderedRun(result, film).run_id)
    assert_standard(film) if transfer == STANDARD else assert_hdr(film, transfer)

    [shot] = [shot for shot in story if shot.day == _PHOTO_DAY]
    frame = _frame(film, shot.middle)
    orange, white = _codes(_linear(np.array([_ORANGE, _WHITE]) / 255), transfer)
    table = _parts_like(frame, orange, _WITHIN[transfer])
    rows, columns = (np.flatnonzero(table.sum(axis) > 20) for axis in (1, 0))
    assert len(rows) and len(columns), "the table isn't in the film"
    left, top, right, bottom = _TABLE
    high = len(columns) * (bottom - top) * _HIGH / ((right - left) * _WIDE)
    assert len(rows) >= 0.6 * high, "most of the table is cut"
    # A white line at the forehead of the one and one at the chin of the other.
    middle = np.median(frame[0][:, frame.shape[2] // 2 - 20 : frame.shape[2] // 2 + 20], axis=1)
    lines = np.concatenate([[0], (middle > (orange[0] + white[0]) / 2).astype(int)])
    assert (np.diff(lines) == 1).sum() == 2, "a face is cut"


def _parts_like(frame: np.ndarray, colour: np.ndarray, within: int) -> np.ndarray:
    return (np.abs(frame - colour[:, None, None]) <= within).all(axis=0)


def _photo_of_a_table(path: Path) -> None:
    picture = np.full((_HIGH, _WIDE, 3), _BANDED, np.uint8)
    for at in (_FACES[0] + 0.012, _FACES[1] - 0.012):
        picture[
            round(at * _HIGH) - 5 : round(at * _HIGH) + 5, _WIDE * 4 // 10 : _WIDE * 6 // 10
        ] = _WHITE
    left, top, right, bottom = _TABLE
    picture[
        round(top * _HIGH) : round(bottom * _HIGH), round(left * _WIDE) : round(right * _WIDE)
    ] = _ORANGE
    Image.fromarray(picture).save(path, quality=95)
    _add_gain_map(path, even=0)
