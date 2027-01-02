"""What a film of a year of faces is measured by in HDR: what is lighter than white stays lighter
than white, and every colour is evened as in an ordinary film."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import cv2
import numpy as np

from immich_memories.analysis.dynamic.units import Unit
from immich_memories.processing.face_run import FACES, OPENS, Face, run_of
from tests.approved_evening import approved, as_ordinary, in_the_film
from tests.e2e.fake_immich import FakeImmichServer, _add_gain_map
from tests.e2e.fake_library import HELD_PICTURES
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.cuts import story_of
from tests.integration.features.film_slice import FilmSlice
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    PQ,
    STANDARD,
    assert_hdr,
    assert_standard,
    frame_at,
    frames_of,
    light_of,
    share_of,
)
from tests.integration.features.hlg_days import as_hlg, hlg_days
from tests.integration.features.mixed_colours import assert_as_in_a_standard_film, video_values
from tests.integration.features.real_editor import library_with_held
from tests.integration.features.test_face_run_in_a_film import (
    _HEIGHT,
    _NEVER_LOOKED,
    _SMILING,
    _WIDTH,
    _draw,
    _made,
    _runs,
    _stands,
)

# The shortest film whose shots leave time for a run.
_SECONDS = 90
# Frames a second of the film.
_RATE = 30
# How many frames away from where it is a run's start may have been read.
_OFF = 6
# A gain that leaves the lighter half of the window under the most light a photo can have, so
# that both halves can still be told apart.
_GAIN = 90
# Some panes of the window are this blue on every photo, in OpenCV's order.
_BLUE = (120, 50, 30)
# How far a colour may be from its own, of 1024 codes, as for every effect in HDR.
_SAME = 8
_IN_STANDARD = {**HDR_OUTPUT, "IMMICH_MEMORIES_OUTPUT__HDR_MODE": "sdr"}


@contextmanager
def library_in(
    transfer: str, root: Path, fake_immich: FakeImmichServer, *, last_is_plain: bool = False
) -> Iterator[FakeImmichServer]:
    """The same portraits before a window of two lights, every second with a gain map: the last of
    a run too, unless it is to be plain. The film takes its HDR from the videos,
    which are the same but for that: both kinds of film have the same shots."""
    videos = hlg_days(date(2024, 8, 21), 38)
    held = (*HELD_PICTURES, *_SMILING, *videos)
    with library_with_held(root / "immich", fake_immich, held) as server:
        for number, picture in enumerate(_SMILING):
            path = server.photo_paths[picture.asset_id]
            _draw(number, path)
            _put_a_window(number, path)
            if _has_gain_map(picture.asset_id) != last_is_plain:
                _add_gain_map(path, _GAIN)
        with server.serving(as_hlg(root, videos, transfer)):
            yield server


def _has_gain_map(asset_id: str) -> bool:
    return int(asset_id.split("-")[1]) % 2 == 0


def _put_a_window(number: int, path) -> None:
    """Round the face the photo is a bright window: its left half a little less so. Higher up,
    every photo has other panes dark blue: photos too much alike are left out of a film."""
    photo = cv2.imread(str(path))
    x, y, wide, _ = _stands(number)
    middle = round(x * _WIDTH), round(y * _HEIGHT)
    away = np.full((_HEIGHT, _WIDTH), 255, np.uint8)
    cv2.circle(away, middle, round(wide * _WIDTH * 0.95), 0, -1)
    window = np.full((_HEIGHT, _WIDTH), 255, np.uint8)
    window[:, : middle[0]] = 225
    panes = np.random.default_rng(number).integers(0, 2, (6, 8), np.uint8)
    panes = cv2.resize(panes, (_WIDTH, round(_HEIGHT * 0.6)), interpolation=cv2.INTER_NEAREST)
    window = cv2.cvtColor(window, cv2.COLOR_GRAY2BGR)
    window[: len(panes)][panes > 0] = _BLUE
    photo[away > 0] = window[away > 0]
    cv2.imwrite(str(path), photo, [cv2.IMWRITE_JPEG_QUALITY, 95])


def _shown(film: FilmSlice, run: Unit) -> tuple[int, list[tuple[int, int]]]:
    """The film's frame a run starts on, and which of its faces it shows for how many."""
    near = film.starts_at(run)
    opens = film.enters_at(run)[-1] - near
    frames = round(opens * _RATE)
    shown = run_of(len(run.pictures) - 1, frames)
    # The run takes the nearest frame to count out its faces. The opening waits for its
    # time, so the face before it sometimes stays one frame longer.
    if frames / _RATE + 1e-6 < opens:
        number, stay = shown[-1]
        shown[-1] = number, stay + 1
    return _first_frame(film.film, round(near * _RATE), [stay for _, stay in shown]), shown


def _opening(film: FilmSlice, run: Unit, transfer: str) -> np.ndarray:
    """The frames in which the last face opens onto its photo, in ordinary video's values."""
    at, shown = _shown(film, run)
    first = at + sum(stay for _, stay in shown)
    frames = frames_of(film.film, (first - 0.5) / _RATE, OPENS)
    return video_values(frames.astype(float), transfer) * 255


def _faces(film: FilmSlice, run: Unit) -> Iterator[tuple[str, np.ndarray]]:
    """Each photo whose face the run shows, and the frame in the middle of its time."""
    at, shown = _shown(film, run)
    for number, stay in shown:
        yield run.pictures[number].asset_id, frame_at(film.film, (at + stay // 2) / _RATE)
        at += stay


def _first_frame(film: Path, near: int, stays: list[int]) -> int:
    """The film's frame a run starts on: the one from which the picture changes at every face, and
    at no other frame. `near` is that to a few frames, and the quick faces have only three."""
    first = max(1, near - _OFF)
    # From the middle of a frame, so that no rounding gives the one beside it.
    frames = frames_of(film, (first - 0.5) / _RATE, (sum(stays) + 2 * _OFF) / _RATE)
    changes = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2, 3))
    faces = np.cumsum([0, *stays[:-1]])
    starts = []
    for shift in range(2 * _OFF + 1):
        within = changes[shift : shift + sum(stays) - 1]
        comes = np.zeros(len(within), bool)
        comes[faces[1:] - 1] = True
        if within[comes].min() > within[~comes].max():
            starts.append(first + shift)
    assert len(starts) == 1, (near, starts, changes.round(1).tolist())
    return starts[0]


def _lights(frame: np.ndarray, transfer: str) -> list[float]:
    """How light both halves of the window are. The lower corners of the screen are farther from
    the face than anything of the portrait."""
    low = frame[-4:]
    return [float(np.median(light_of(side, transfer))) for side in (low[:, :6], low[:, -6:])]


def _blue(frame: np.ndarray) -> tuple[int, ...] | None:
    """The colour of the blue panes on a frame, or None where it shows next to nothing of them."""
    blue = frame[frame[..., 1] > 512 + 40]
    if not len(blue):
        return None
    colours, counts = np.unique(blue, axis=0, return_counts=True)
    colour = tuple(int(code) for code in colours[counts.argmax()])
    return colour if share_of(frame, colour, 4) >= 0.01 else None


def _evened(own: tuple[int, ...], face: Face, tint: np.ndarray, transfer: str) -> tuple[int, ...]:
    """A colour of a photo, brought as near to the others as the approved look brings it."""
    kind = "pq" if transfer == PQ else "hlg"
    luma, blue, red = (own[0] - 64) / 876, (own[1] - 512) / 896, (own[2] - 512) / 896
    r, b = luma + 1.4746 * red, luma + 1.8814 * blue
    film = np.array([[[r, (luma - 0.2627 * r - 0.0593 * b) / 0.678, b]]])
    [[(r, g, b)]] = in_the_film(approved(as_ordinary(film, kind), face, tint), kind)
    luma = 0.2627 * r + 0.678 * g + 0.0593 * b
    codes = 64 + 876 * luma, 512 + 896 * (b - luma) / 1.8814, 512 + 896 * (r - luma) / 1.4746
    return tuple(round(float(code)) for code in codes)


def _blue_on_its_own(plain: FilmSlice) -> dict[bool, tuple[int, ...]]:
    """The blue of the photos in a film without the run: with a gain map, and without."""
    shots = story_of(plain.home, str(plain.cut["__run_id__"]))
    alone = {}
    for row, shot in zip(plain.cut["carriers"], shots, strict=True):
        if row["asset_id"].startswith("smiles-"):
            # The film ends on its last photo, which may be out of sight by then.
            blue = _blue(frame_at(plain.film, shot.middle))
            if blue:
                alone[_has_gain_map(row["asset_id"])] = blue
    return alone


def assert_a_bright_window_keeps_its_light_and_its_colour(
    tmp_path: Path, server: FakeImmichServer, outbound_trap: OutboundTrap, transfer: str
) -> None:
    film = _made(tmp_path / "film", server, outbound_trap, seconds=_SECONDS, **HDR_OUTPUT)

    assert_hdr(film.film, transfer)
    [run] = _runs(film)
    faces = list(_faces(film, run))
    lights = [_lights(frame, transfer) for asset_id, frame in faces if _has_gain_map(asset_id)]
    assert len(lights) >= 8, [row.asset_id for row in run.pictures]
    print("window", transfer, [(round(a, 2), round(b, 2)) for a, b in lights])
    left, right = np.median(lights, axis=0)
    # White is 1. Cut off there, both halves would be the same.
    assert right > 1.2, lights
    assert right > left * 1.1, lights

    plain = _made(
        tmp_path / "plain", server, outbound_trap, _NEVER_LOOKED, seconds=_SECONDS, **HDR_OUTPUT
    )
    assert_hdr(plain.film, transfer)
    assert not _runs(plain)
    alone = _blue_on_its_own(plain)
    assert alone.keys() == {True, False}, alone
    places = {key: Face.from_record(row) for key, row in run.options[FACES].items()}
    last = run.pictures[-1].asset_id
    tint = np.median([places[key].tint for key in (*(one for one, _ in faces), last)], axis=0)
    for gain_map, own in alone.items():
        wanted, seen = [], []
        for asset_id, frame in faces:
            blue = _blue(frame) if _has_gain_map(asset_id) == gain_map else None
            if blue:
                wanted.append(_evened(own, places[asset_id], tint, transfer))
                seen.append(blue)
        off = np.abs(np.subtract(seen, wanted)).max(axis=1)
        said = "gain map" if gain_map else "standard", "alone", own, "wanted", wanted, "seen", seen
        print("blue", transfer, *said)
        assert len(seen) >= 5, said
        assert off.max() <= _SAME, said


def assert_the_last_face_opens_as_in_a_standard_film(
    tmp_path: Path, server: FakeImmichServer, outbound_trap: OutboundTrap, transfer: str
) -> None:
    film = _made(tmp_path / "film", server, outbound_trap, seconds=_SECONDS, **HDR_OUTPUT)
    assert_hdr(film.film, transfer)
    standard = _made(tmp_path / "standard", server, outbound_trap, seconds=_SECONDS, **_IN_STANDARD)
    assert_standard(standard.film)
    (run,), (as_standard,) = _runs(film), _runs(standard)
    ids = [row.asset_id for row in run.pictures]
    assert ids == [row.asset_id for row in as_standard.pictures]
    # Every second one, in a library whose last is plain: a gain map would make this photo lighter
    # than a standard film can show it.
    assert _has_gain_map(ids[-1])

    seen = _opening(film, run, transfer)
    wanted = _opening(standard, as_standard, STANDARD)
    # The photo does open: what is measured isn't one still picture.
    assert np.abs(wanted[-1] - wanted[0]).mean() > 10
    assert_as_in_a_standard_film(f"opening {transfer}", seen, wanted)
