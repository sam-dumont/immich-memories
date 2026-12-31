"""A year of somebody's face in the finished film: the eyes in one place on every picture, then the
last one opens to its whole photo.

The film is a whole `generate` with the effects this version ships and its own face detector. The
photos are portraits of the fixture library, laid at another place, size and angle for each day.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from functools import cache
from pathlib import Path

import cv2
import numpy as np
import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import HELD_PICTURES, HOME, Face, Picture
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import FilmSlice, make_film, stretches_apart
from tests.integration.features.group_films import _span
from tests.integration.features.real_editor import library_with_held

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.face-run"),
]

_ASKED = (
    *("--person", "Kit", "--year", "2025", "--birthday", "07-05", "--include-photos"),
    *("--orientation", "portrait"),
)
_WIDTH, _HEIGHT = 1500, 2000
_PORTRAITS = Path(__file__).parents[2] / "e2e" / "fixtures" / "library"
# Kit from the front, the middle of the face and its width on the photo, and both pupils.
_KIT = (
    ("cast-0710-kit-grinning", (235, 155), 190, ((193.5, 142.8), (278.1, 125.4))),
    ("cast-0711-kit-and-the-lollipop", (422, 262), 200, ((382.3, 212.8), (472.8, 223.3))),
    ("cast-0711-kit-with-the-braid", (251, 165), 160, ((208.5, 143.1), (292.3, 143.9))),
)
_NO_DETECTOR = """
from pathlib import Path as _Path

from immich_memories.photos import face_detector as _face_detector

_face_detector._MODEL = _Path("no-such-file.onnx")
"""
_NEVER_LOOKED = """
from immich_memories.analysis.structure import extra_pictures as _extra_pictures

_extra_pictures.whose_time = lambda *_args: None
_extra_pictures.FaceSearch.clear = lambda *_args: {}
"""


def _stands(number: int) -> tuple[float, float, float, float]:
    """Where the face is on each photo: its middle and width in shares, and how it leans."""
    return (
        0.4 + 0.02 * (number * 7 % 11),
        0.36 + 0.02 * (number * 3 % 7),
        0.4 + 0.02 * (number % 6),
        float(number * 5 % 13 - 6),
    )


def _taken(number: int) -> Picture:
    x, y, wide, _ = _stands(number)
    high = wide * _WIDTH / _HEIGHT * 1.3
    # Nobody took a photo of Kit in the first month of the year, so a run has none there.
    day = date(2024, 8, 10) + timedelta(days=round(3.67 * number))
    return replace(
        HELD_PICTURES[0],
        asset_id=f"smiles-{number:02}",
        filename=f"IMG_8{number:03}.jpg",
        taken_at=f"{day.isoformat()}T10:00:00.000Z",
        caption=f"Kit looking at the camera, number {number}",
        scene=f"smiles-{number}",
        place=HOME,
        # The film has its last photos, and leaves most of the others out.
        is_favorite=number in (87, 88, 89),
        drop_reason=None,
        people=("Kit",),
        faces=(Face("Kit", x - wide / 2, y - high / 2, wide, high),),
        width=_WIDTH,
        height=_HEIGHT,
        size=(_WIDTH, _HEIGHT),
    )


_SMILING = tuple(_taken(number) for number in range(90))


def _draw(number: int, path: Path) -> None:
    """One of the portraits at this day's place, on a wall like no other day's."""
    name, middle, wide, _ = _KIT[number % len(_KIT)]
    x, y, wanted, leans = _stands(number)
    move = cv2.getRotationMatrix2D(middle, leans, wanted * _WIDTH / wide)
    move[:, 2] += (x * _WIDTH - middle[0], y * _HEIGHT - middle[1])
    portrait = cv2.imread(str(_PORTRAITS / f"{name}.jpg"))
    laid = cv2.warpAffine(portrait, move, (_WIDTH, _HEIGHT), flags=cv2.INTER_CUBIC)
    there = cv2.warpAffine(np.full(portrait.shape[:2], 255, np.uint8), move, (_WIDTH, _HEIGHT))
    wall = np.random.default_rng(number).integers(40, 200, (20, 15, 3), np.uint8)
    wall = cv2.resize(wall, (_WIDTH, _HEIGHT), interpolation=cv2.INTER_NEAREST)
    face = np.zeros((_HEIGHT, _WIDTH), np.uint8)
    reach = round(wanted * _WIDTH * 0.95)
    cv2.circle(face, (round(x * _WIDTH), round(y * _HEIGHT)), reach, 255, -1)
    seen = (there > 0) & (face > 0)
    cv2.imwrite(str(path), np.where(seen[..., None], laid, wall), [cv2.IMWRITE_JPEG_QUALITY, 93])


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    root = tmp_path_factory.mktemp("faces") / "immich"
    with library_with_held(root, fake_immich, (*HELD_PICTURES, *_SMILING)) as server:
        for number, picture in enumerate(_SMILING):
            _draw(number, server.photo_paths[picture.asset_id])
        yield server


def _made(
    root: Path,
    library: FakeImmichServer,
    trap: OutboundTrap,
    *effects: str,
    seconds: int = 90,
    **env: str,
) -> FilmSlice:
    asked = (*_ASKED, "--duration", str(seconds))
    return make_film(root, library, *asked, effects="".join(effects), env=trap.env() | env)


def _runs(film: FilmSlice) -> list:
    return [unit for unit in film.plan.units if unit.effect == "face_run"]


def _frame(film: FilmSlice, second: float) -> np.ndarray:
    size = (720, 1280)
    command = ["ffmpeg", "-v", "error", "-ss", f"{second:.3f}", "-i", str(film.film)]
    command += ["-frames:v", "1", "-vf", f"scale={size[0]}:{size[1]}"]
    command += ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    pixels = subprocess.run(command, capture_output=True, check=True).stdout
    return np.frombuffer(pixels, np.uint8).reshape(size[1], size[0], 3)


# Where a run puts the eyes, in shares of the width of the screen.
_PLACES = np.array([[1 / 3, 20 / 27], [2 / 3, 20 / 27]])


@cache
def _known() -> list[tuple]:
    """What can be recognised of each portrait's face, and where its pupils are."""
    portraits = []
    for name, middle, wide, pupils in _KIT:
        grey = cv2.imread(str(_PORTRAITS / f"{name}.jpg"), cv2.IMREAD_GRAYSCALE)
        face = cv2.circle(np.zeros_like(grey), middle, round(wide * 0.8), 255, -1)
        points, marks = cv2.SIFT_create().detectAndCompute(grey, face)
        portraits.append((points, marks, np.array([pupils])))
    return portraits


def _eyes(frame: np.ndarray) -> np.ndarray:
    """Where the pupils of the portrait on a frame are, in shares of its width. The portrait is
    found by its own marks: the app's eye finder would add its own error to what it measures."""
    points, marks = cv2.SIFT_create().detectAndCompute(
        cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), None
    )
    best, move = 0, None
    for known, wanted, pupils in _known():
        two = cv2.BFMatcher().knnMatch(wanted, marks, k=2)
        same = [one for one, other in two if one.distance < 0.75 * other.distance]
        if len(same) < 8:
            continue
        here = np.array([known[one.queryIdx].pt for one in same])
        there = np.array([points[one.trainIdx].pt for one in same])
        found, fits = cv2.estimateAffinePartial2D(here, there, ransacReprojThreshold=2.0)
        if found is not None and fits.sum() > best:
            best, move = int(fits.sum()), cv2.transform(pupils, found)[0]
    assert move is not None and best >= 8, "nobody is on this frame"
    return move / frame.shape[1]


def _apart_when_filling(asset_id: str) -> float:
    """How far apart the pupils of a photo are when it fills the screen from top to bottom, in
    shares of the screen's width."""
    number = int(asset_id.split("-")[1])
    _, _, wide, (left, right) = _KIT[number % len(_KIT)]
    on_the_photo = float(np.hypot(right[0] - left[0], right[1] - left[1])) / wide
    leans = np.deg2rad(_stands(number)[3]) - np.arctan2(right[1] - left[1], right[0] - left[0])
    across = on_the_photo * _stands(number)[2] * abs(np.cos(leans))
    return float(across * _WIDTH / _HEIGHT * 16 / 9)


def _in_place(frames: list[np.ndarray]) -> bool:
    """Whether the eyes are at the same two points on every frame, a third of its width apart.
    One of the portraits looks past the camera: the app's eye finder has its far pupil 2% too near
    the nose, whichever of its days a run shows."""
    off = np.abs(np.array([_eyes(frame) for frame in frames]) - _PLACES)
    return bool(np.median(off) < 0.005 and off.max() < 0.023)


def _moved(frame: np.ndarray, by: float) -> np.ndarray:
    """The frame with everything on it moved right and down, by a share of its width."""
    return np.roll(frame, (round(by * frame.shape[1]),) * 2, axis=(0, 1))


# A machine with no graphics card and no language model, and what this one has.
_PLAIN_MACHINE = {
    "IMMICH_MEMORIES_TIER": "basic",
    "IMMICH_FORCE_CPU": "1",
    "IMMICH_MEMORIES_HARDWARE__ENABLED": "false",
    "IMMICH_MEMORIES_LLM__ENABLED": "false",
}


@pytest.mark.parametrize("machine", [{}, _PLAIN_MACHINE], ids=["as-it-is", "no-gpu-no-llm"])
def test_the_eyes_stay_in_one_place_through_the_year_and_the_last_photo_opens(
    tmp_path, library, outbound_trap: OutboundTrap, machine
):
    film = _made(tmp_path, library, outbound_trap, **machine)

    said = [line for line in film.result.output.splitlines() if "faces" in line]
    assert len(_runs(film)) == 1, said
    [run] = _runs(film)
    assert len(run.extra) >= 24
    days = [row.taken_at for row in run.pictures[:-1]]
    assert days == sorted(days)
    assert len(days) >= 29 and days[0] >= "2024-08-09"
    cut = [row["asset_id"] for row in film.cut["carriers"]]
    assert run.chosen[0] in cut and not set(run.extra) & set(cut)
    starts, ends = _span(film, run)
    opens = starts + (ends - starts) * run.pictures[-1].enters / run.beats
    frames = [_frame(film, at) for at in np.arange(starts + 0.07, opens - 0.05, 0.15)]
    assert (
        sum(np.abs(b.astype(int) - a).mean() > 6 for a, b in zip(frames, frames[1:], strict=False))
        >= 15
    )
    assert _in_place(frames), [_eyes(frame) - _PLACES for frame in frames]
    # What is measured does see a run that is a little out of place, and one frame that is.
    for way in (1, -1):
        assert not _in_place([_moved(frame, way * 0.0085) for frame in frames])
        assert not _in_place([*frames[1:], _moved(frames[0], way * 0.026)])
    # Then the photo itself fills the screen. It comes nearer so slowly, 3% in six seconds, that it
    # has opened and nothing else moves.
    first, then = (_eyes(_frame(film, at)) for at in (ends - 1.2, ends - 0.6))
    wide = first[1][0] - first[0][0]
    assert 1 <= wide / _apart_when_filling(run.chosen[0]) < 1.03
    assert (then[1][0] - then[0][0]) / wide == pytest.approx(1.003, abs=0.008)
    assert np.abs(then - first).max() < 0.006


def test_without_the_detector_the_film_is_as_it_was_and_one_line_says_so(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = _made(tmp_path / "without", library, outbound_trap, _NO_DETECTOR)
    before = _made(tmp_path / "before", library, outbound_trap, _NEVER_LOOKED)

    assert film.result.output.count("No run of faces") == 1
    assert film.plan == before.plan and not _runs(film)
    assert stretches_apart(film.film, before.film, by=4) == []
