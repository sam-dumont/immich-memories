"""The fades of an HDR film that are no plain crossfade: through its pictures' blur, through white or
black at both ends, and the last face of a run. All as light as in an ordinary film."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.face_run import Face, FaceRun
from immich_memories.processing.picture_mix import OrdinaryRgb, as_film_rgb, as_ordinary_rgb
from immich_memories.processing.streaming_frame_blender import FrameBlender
from immich_memories.titles.cpu_video import _fading
from immich_memories.titles.encoding import standalone_title_encoding_plan
from immich_memories.titles.last_picture import IntoColour
from tests.test_hdr_groups_and_ending import _as_light
from tests.test_picture_mix import _bars

_SIZE = (320, 180)
_DARK, _LIGHT, _BLUE, _YELLOW = (34, 26, 40), (226, 220, 200), (30, 60, 160), (225, 185, 40)
_TRANSFERS = pytest.mark.parametrize("transfer", ["pq", "hlg"])
_COLOURS = pytest.mark.parametrize("colour", ["white", "black"])


class _Sink:
    def __init__(self) -> None:
        self.frames: list[np.ndarray] = []

    def write_frame(self, frame: np.ndarray) -> None:
        self.frames.append(np.array(frame))


def _dip(transfer: str | None) -> list[np.ndarray]:
    sink = _Sink()
    blender = FrameBlender(
        sink, *_SIZE, is_hdr=transfer is not None, dip_color="blur", transfer=transfer
    )
    before, after = _bars(_LIGHT, _DARK, _SIZE, transfer), _bars(_BLUE, _YELLOW, _SIZE, transfer)
    blender.emit_dip(iter([before] * 8), 8, rising=False)
    blender.emit_dip(iter([after] * 8), 8, rising=True)
    return sink.frames


@_TRANSFERS
def test_a_dip_through_the_pictures_blur_is_as_light_as_in_an_ordinary_film(transfer):
    film, ordinary = _dip(transfer), _dip(None)

    for at in (3, 7, 10, 13):
        _as_light(film[at], ordinary[at], transfer)
    np.testing.assert_array_equal(film[-1], _bars(_BLUE, _YELLOW, _SIZE, transfer))


def _solid(colour: str) -> tuple[int, int, int]:
    return (255, 255, 255) if colour == "white" else (0, 0, 0)


def _mixed(share: float, colour: str) -> np.ndarray:
    """An ordinary film's two bars with this share of the colour over them."""
    one, other = (
        tuple(np.array(bar) * (1 - share) + np.array(_solid(colour)) * share)
        for bar in (_LIGHT, _BLUE)
    )
    return _bars(one, other, _SIZE, None)


@_TRANSFERS
@_COLOURS
def test_an_ending_goes_to_its_colour_as_in_an_ordinary_film(colour, transfer):
    frame = _bars(_LIGHT, _BLUE, _SIZE, transfer)
    ending = IntoColour(*_SIZE, HdrTransfer(transfer), colour, 0.001)

    # As far as the colour has come: a little into the picture's softening, half, all.
    for progress, share in ((0.6, 0.5), (1.0, 1.0)):
        _as_light(ending.draw(frame, progress), _mixed(share, colour), transfer)
    assert ending.draw(frame, 0.0) is frame


@_TRANSFERS
@_COLOURS
def test_a_title_comes_out_of_its_colour_as_in_an_ordinary_film(colour, transfer):
    frame = _bars(_LIGHT, _BLUE, _SIZE, transfer)
    plan = replace(standalone_title_encoding_plan(), target_transfer=HdrTransfer(transfer))
    draw = _fading(plan, _SIZE, 10.0, (0.8, (2.0, 1.0), colour))
    assert draw is not None

    for at, share in ((0, 1.0), (4, 0.5), (25, 0.5), (29, 0.9)):
        _as_light(draw(frame, at), _mixed(share, colour), transfer)
    assert draw(frame, 8) is frame and draw(frame, 20) is frame


@_TRANSFERS
@_COLOURS
def test_a_picture_fades_in_ordinary_values(colour, transfer):
    video = np.array([[_LIGHT, _BLUE, _DARK, _YELLOW]], np.float32) / 255
    film = np.rint(as_film_rgb(video, transfer) * 65535).astype(np.uint16)
    space = OrdinaryRgb(transfer)

    seen = as_ordinary_rgb(space.faded(film, 0.4, colour).astype(np.float32) / 65535, transfer)

    assert np.abs(seen - (video * 0.4 + 0.6 * (colour == "white"))).max() < 1 / 255
    assert space.faded(film, 1.0, colour) is film


@_TRANSFERS
def test_the_last_face_opens_as_light_as_in_an_ordinary_film(transfer):
    """Its own light comes back while the photo opens, and beside a narrow one lies its blurred edge."""
    stripes = np.array([_LIGHT, _DARK, _YELLOW, _BLUE], np.uint8)[np.arange(300) // 6 % 4]
    video = np.repeat(stripes[None], 420, 0)
    film = np.rint(as_film_rgb(video.astype(np.float32) / 255, transfer) * 65535)
    faces = [Face(((0.3, 0.4), (0.5, 0.4)), light, (10.0, 14.0)) for light in (0.3, 0.9)]

    def frames(photo: np.ndarray, kind: str | None) -> list[np.ndarray]:
        run = FaceRun(faces, (180, 320), kind)
        opening = run.opening(photo, (0.0, 0.0, 0.7, 1.0))
        return [run.face(0, photo), *(opening(n / 30) for n in range(0, 50, 4))]

    pairs = zip(frames(film.astype(np.uint16), transfer), frames(video, None), strict=True)
    for shown, ordinary in pairs:
        seen = as_ordinary_rgb(shown.astype(np.float32) / 65535, transfer)
        off = np.abs(np.clip(seen, 0, 1) - ordinary / 255.0)
        assert np.percentile(off, 98) <= 4 / 255
