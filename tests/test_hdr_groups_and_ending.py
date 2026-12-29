"""The ending, groups and shared screens of an HDR film fade and darken as in an ordinary one."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.group_frames import GroupPainter, blurred_canvas
from immich_memories.processing.group_scene import Crop, Moment, Pose, Shadow
from immich_memories.processing.join_canvas import Canvas
from immich_memories.processing.picture_mix import (
    RGB_WHITE,
    Ordinary,
    OrdinaryRgb,
    as_film_rgb,
    as_ordinary_rgb,
)
from immich_memories.processing.shared_slot_renderer import CanvasFrame
from immich_memories.processing.shot_layout import cell_boxes
from immich_memories.processing.slot_motion import cell_pose
from immich_memories.processing.slot_timing import SlotTiming
from immich_memories.titles.last_picture import LastPicture
from tests.test_picture_mix import _as_the_film_has_it, _bars

_SIZE = (320, 180)
_DARK, _LIGHT, _BLUE, _YELLOW = (34, 26, 40), (226, 220, 200), (30, 60, 160), (225, 185, 40)
_TRANSFERS = pytest.mark.parametrize("transfer", ["pq", "hlg"])


def _as_light(film: np.ndarray, ordinary: np.ndarray, transfer: str, size=_SIZE) -> None:
    """An ordinary film has eight bits, and one of its steps is up to six of an HDR film's."""
    width, height = size
    luma = film[: width * height].reshape(height, width)
    colour = film[width * height :].reshape(2, height // 2, width // 2)
    seen = np.stack([luma[::2, ::2], *colour], -1).astype(float)
    wanted = _as_the_film_has_it(ordinary, size, transfer)
    assert np.percentile(np.abs(seen - wanted), 98) <= 8


@_TRANSFERS
def test_the_last_picture_loses_as_much_light_as_in_an_ordinary_film(transfer):
    films = {
        kind: LastPicture(*_SIZE, HdrTransfer(kind)).draw(
            _bars(_LIGHT, _BLUE, _SIZE, None if kind == "none" else kind), 0.8
        )
        for kind in ("none", transfer)
    }

    _as_light(films[transfer], films["none"], transfer)


def _fades() -> dict[str, Moment]:
    whole = Pose(0, 160, 90, 320, 180, 0, 1, Crop())
    small = Pose(1, 160, 90, 120, 90, 6, 1, Crop())
    shadow = Shadow(0.0, 6.0, 8.0, 0.4)
    return {
        "photo": Moment((small,), alone=0.5, photo=whole),
        "ground": Moment((small,), ground=0.5, light=0.8),
        "veil": Moment((small, small), veil=0.5),
        "coming": Moment((Pose(1, 160, 90, 120, 90, 6, 0.5, Crop()),)),
        "shadow": Moment((Pose(1, 160, 90, 120, 90, 0, 1, Crop(), shadow=shadow),)),
    }


@_TRANSFERS
@pytest.mark.parametrize("fade", sorted(_fades()))
def test_a_fade_inside_a_group_looks_as_in_an_ordinary_film(fade, transfer):
    colours = np.array([_LIGHT, _BLUE, _DARK, _YELLOW]) / 255
    space = OrdinaryRgb(transfer)

    def frame(hdr: bool) -> np.ndarray:
        def picture(colour) -> np.ndarray:
            video = np.full((180, 320, 3), colour, np.float32)
            if not hdr:
                return np.rint(video * 255).astype(np.uint8)
            film = np.rint(as_film_rgb(video, transfer) * 65535).astype(np.uint16)
            return space.there(film)

        photo, other, *grounds = (picture(colour) for colour in colours)
        painter = GroupPainter(_SIZE, [photo, other], grounds, film=space.back if hdr else None)
        return painter.frame(_fades()[fade])

    film, ordinary = frame(True), frame(False)

    assert film.dtype == np.uint16
    seen = as_ordinary_rgb(film.astype(np.float32) / 65535, transfer)
    # Where eight bits are rounded, two mixed pictures are off by one step.
    assert np.percentile(np.abs(seen - ordinary / 255), 99) <= 2.1 / 255


@_TRANSFERS
def test_a_picture_comes_back_from_ordinary_values_with_its_highlights(transfer):
    """From the darkest to three times the light of white, and colours ordinary video hasn't got."""
    rng = np.random.default_rng(2)
    grey, colour = rng.uniform(0.12, 0.65, (200, 300, 1)), rng.uniform(-0.1, 0.1, (200, 300, 3))
    film = np.rint((grey + colour) * 65535).astype(np.uint16)
    film[0, 0], film[0, 1] = (45000, 45000, 45000), (65535, 65535, 65535)
    space = OrdinaryRgb(transfer)

    ordinary = space.there(film)
    back = space.back(ordinary)

    assert ordinary[0, 1].min() > ordinary[0, 0].min() > RGB_WHITE * 0.8 and ordinary.min() < 0
    # Within one step of the ten bits a film has.
    off = np.abs(back.astype(int) - film) / 64
    assert np.percentile(off, 99) <= 1


@_TRANSFERS
def test_the_ground_of_a_group_is_the_one_an_ordinary_film_has(transfer):
    colours = np.repeat(np.array([_LIGHT, _BLUE]) / 255, 100, 0)[None].repeat(150, 0)
    ordinary = blurred_canvas(np.rint(colours * 255).astype(np.uint8), _SIZE)
    film = np.rint(as_film_rgb(colours.astype(np.float32), transfer) * 65535).astype(np.uint16)

    ground = blurred_canvas(OrdinaryRgb(transfer).there(film), _SIZE)

    assert np.abs(ground / RGB_WHITE - ordinary / 255).max() <= 2 / 255


@_TRANSFERS
def test_a_picture_that_fades_into_a_shared_screen_mixes_in_ordinary_values(transfer):
    """Behind it lies its own blur, so what is light or dark in it shows the mix."""
    boxes = cell_boxes(_SIZE, 2)
    timing = SlotTiming.around(4.0, 0.5, 0.5, "drift")
    cells = [_bars(_LIGHT, _DARK, (box.width, box.height), transfer) for box in boxes]
    layout = CanvasFrame(*_SIZE, ten_bit=True, transfer=transfer)
    space = Ordinary(Canvas(*_SIZE, 30.0, transfer=transfer))
    halfway = next(t for t in np.arange(0, 4, 0.02) if 0.3 < timing.progress(t) < 0.7)

    def seen(t: float) -> np.ndarray:
        frame = layout.blank()
        layout.compose(frame, cells, boxes, t, timing)
        light = space.there(frame)[: _SIZE[0] * _SIZE[1]].reshape(_SIZE[1], _SIZE[0])
        return np.array(
            [light[b.y + b.height // 2, b.x + b.width * n // 8] for b in boxes for n in (3, 5)],
            float,
        )

    behind, there = seen(0.0), seen(2.0)
    assert np.abs(there - behind).min() > 20
    shares = [cell_pose(n, halfway, timing, stacked=False).opacity for n in (0, 0, 1, 1)]
    wanted = behind + (there - behind) * shares
    assert seen(halfway) == pytest.approx(wanted, abs=4)
