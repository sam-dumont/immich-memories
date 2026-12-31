"""One person through time in the finished film: the same place on the screen on every picture.

The film is a whole `generate` with the effects this version ships. Only the outline model is a
stand-in, and it does look at the picture it is given: it finds the figure drawn on it.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import HELD_PICTURES, HOME, Face, Picture
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import FilmSlice, make_film, stretches_apart
from tests.integration.features.group_films import _span
from tests.integration.features.real_editor import library_with_held

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("photos.one-person"),
]

_ASKED = (
    *("--memory-type", "year_in_review", "--year", "2025", "--include-photos"),
    *("--orientation", "portrait"),
)
_WIDTH, _HEIGHT = 1500, 2000
# WHY: the fixture library has few photos of anybody, and few groups in a minute of film. Which
# of them a run takes the place of is the planner's own test.
_SMALL_LIBRARY = """
from immich_memories.analysis.dynamic import person_passage as _passage
from immich_memories.analysis.structure import person_search as _search

_search._ENOUGH_PHOTOS = 5
_passage._AROUND, _passage._GROUPS_AT_LEAST = 1000.0, 1
"""
# WHY: the real model is a 38 MB file no test machine has. This one finds the figure by its colour.
_MODEL = """
import numpy as _np

from immich_memories.photos import body_model as _body_model


class _Finds:
    def run(self, _names, feed):
        rgb = feed["pixel_values"][0] * _np.reshape((0.229, 0.224, 0.225), (3, 1, 1))
        rgb += _np.reshape((0.485, 0.456, 0.406), (3, 1, 1))
        figure = (rgb[0] > 0.55) & (rgb[2] > 0.55) & (rgb[1] < 0.45)
        scores = _np.zeros((1, 100), _np.float32)
        boxes = _np.zeros((1, 100, 4), _np.float32)
        masks = _np.full((1, 100, 78, 78), -5, _np.float32)
        if figure.sum() > 500:
            rows, columns = _np.nonzero(figure)
            top, bottom, left, right = rows.min(), rows.max() + 1, columns.min(), columns.max() + 1
            box = (left + right) / 2, (top + bottom) / 2, right - left, bottom - top
            scores[0, 0], boxes[0, 0] = 0.95, _np.array(box) / 312
            masks[0, 0][figure[2::4, 2::4]] = 5
        return scores, boxes, masks


_body_model.BodyModel.open = classmethod(lambda cls, _path: cls(_Finds(), "finds-the-figure"))
"""
_FULL_DISK = """
from sqlalchemy.exc import OperationalError as _OperationalError

from immich_memories.store import face_readings as _face_readings


def _refuse(*_args, **_kwargs):
    raise _OperationalError("insert", {}, OSError("no space left"))


_face_readings.bank_rows = _refuse
"""
_NEVER_LOOKED = """
from immich_memories.analysis.structure import extra_pictures as _extra_pictures

_extra_pictures.runs_of_the_person = lambda *_args, **_kwargs: []
"""


def _figure(number: int) -> tuple[float, float, float]:
    """Where the person stands on each photo: the middle, the top and the height, in shares. By
    turns they have hardly any room above them and hardly any below: laid in one place, one of
    those leaves a strip of the screen free unless the photos are shown a little larger."""
    high = 0.68 + 0.02 * (number % 5)
    return 0.4 + 0.02 * (number * 7 % 11), (0.022, 0.978 - high)[number % 2], high


def _taken(number: int) -> Picture:
    middle, top, high = _figure(number)
    head = high / 7
    wide = head * _HEIGHT / _WIDTH * 0.8
    return replace(
        HELD_PICTURES[0],
        asset_id=f"stands-{number:02}",
        filename=f"IMG_7{number:03}.jpg",
        taken_at=f"2025-{1 + number // 2:02}-{4 + 15 * (number % 2):02}T10:00:00.000Z",
        caption=f"Kit standing in front of a wall, number {number}",
        scene=f"stands-{number}",
        place=HOME,
        is_favorite=False,
        drop_reason=None,
        people=("Kit",),
        faces=(Face("Kit", middle - wide / 2, top, wide, head),),
        width=_WIDTH,
        height=_HEIGHT,
        size=(_WIDTH, _HEIGHT),
    )


_STANDING = tuple(_taken(number) for number in range(22))


def _draw(number: int, path: Path) -> None:
    """The figure in front of a wall of its own, sharp enough and like no other photo."""
    rng = np.random.default_rng(number)
    wall = rng.integers(40, 170, (20, 15), np.uint8)
    picture = Image.fromarray(wall).resize((_WIDTH, _HEIGHT), Image.Resampling.NEAREST)
    picture = Image.merge(
        "RGB", (picture.point(lambda v: v // 2), picture, picture.point(lambda v: v // 2))
    )
    middle, top, high = _figure(number)
    x, y, tall = middle * _WIDTH, top * _HEIGHT, high * _HEIGHT
    draw = ImageDraw.Draw(picture)
    head = tall / 7
    draw.ellipse((x - 0.4 * head, y, x + 0.4 * head, y + head), fill=(230, 30, 230))
    draw.rectangle((x - 0.9 * head, y + 0.95 * head, x + 0.9 * head, y + tall), fill=(230, 30, 230))
    picture.save(path, quality=92)


@pytest.fixture(scope="module")
def library(
    tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    root = tmp_path_factory.mktemp("person") / "immich"
    with library_with_held(root, fake_immich, (*HELD_PICTURES, *_STANDING)) as server:
        for number, picture in enumerate(_STANDING):
            _draw(number, server.photo_paths[picture.asset_id])
        yield server


def _made(
    root: Path,
    library: FakeImmichServer,
    trap: OutboundTrap,
    *effects: str,
    seconds: int = 60,
    **env: str,
) -> FilmSlice:
    child = "".join((_SMALL_LIBRARY, *effects))
    asked = (*_ASKED, "--duration", str(seconds))
    return make_film(root, library, *asked, effects=child, env=trap.env() | env)


def _runs(film: FilmSlice) -> list:
    return [unit for unit in film.plan.units if unit.effect == "one_person"]


def _frame(film: FilmSlice, second: float) -> np.ndarray:
    side = 480
    command = ["ffmpeg", "-v", "error", "-ss", f"{second:.3f}", "-i", str(film.film)]
    command += ["-frames:v", "1", "-vf", f"scale={side}:{side}"]
    command += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    pixels = subprocess.run(command, capture_output=True, check=True).stdout
    return np.frombuffer(pixels, np.uint8).reshape(side, side, 3).astype(np.int16)


def _where_they_are(frame: np.ndarray) -> tuple[float, float, float]:
    """The figure's middle, top and height on a frame, in shares of it."""
    red, green, blue = (frame[..., n].astype(int) for n in range(3))
    figure = (red > 150) & (blue > 150) & (green < 120)
    assert figure.mean() > 0.02, "nobody is on this frame"
    rows, columns = np.flatnonzero(figure.mean(1) > 0.02), np.flatnonzero(figure.mean(0) > 0.02)
    high, wide = frame.shape[:2]
    return (
        (columns[0] + columns[-1]) / 2 / wide,
        rows[0] / high,
        (rows[-1] - rows[0]) / high,
    )


def _bare_edges(frame: np.ndarray) -> list[str]:
    """The edges of a frame that show a photo's blur: its wall has hard edges everywhere."""
    edges = {"top": frame[1], "bottom": frame[-2], "left": frame[:, 1], "right": frame[:, -2]}
    return [name for name, line in edges.items() if np.abs(np.diff(line, axis=0)).max() < 16]


# A machine with no graphics card and no language model, and what this one has.
_PLAIN_MACHINE = {
    "IMMICH_MEMORIES_TIER": "basic",
    "IMMICH_FORCE_CPU": "1",
    "IMMICH_MEMORIES_HARDWARE__ENABLED": "false",
    "IMMICH_MEMORIES_LLM__ENABLED": "false",
}


@pytest.mark.parametrize("machine", [{}, _PLAIN_MACHINE], ids=["as-it-is", "no-gpu-no-llm"])
def test_the_person_never_leaves_their_place_while_the_pictures_change(
    tmp_path, library, outbound_trap: OutboundTrap, machine
):
    film = _made(tmp_path, library, outbound_trap, _MODEL, **machine)

    [run] = _runs(film)
    assert 3 <= len(run.pictures) <= 7
    assert [row.taken_at for row in run.pictures] == sorted(row.taken_at for row in run.pictures)
    chosen = {row["asset_id"] for row in film.cut["carriers"]}
    others = {key for unit in film.plan.units if unit is not run for key in unit.extra}
    assert not set(run.extra) & (chosen | others)
    starts, ends = _span(film, run)
    beat = (ends - starts) / run.beats
    entries = [*(row.enters for row in run.pictures), run.beats]
    frames = [
        _frame(film, starts + beat * (a + b) / 2)
        for a, b in zip(entries, entries[1:], strict=False)
    ]
    assert all(np.abs(two - one).mean() > 3 for one, two in zip(frames, frames[1:], strict=False))
    places = np.array([_where_they_are(frame) for frame in frames])
    assert np.ptp(places, axis=0).max() < 0.012, places
    # A photo is as large as it must be to leave no strip of its blur beside it, also where one
    # has no room above the person and another none below.
    assert {int(key.split("-")[1]) % 2 for key in run.extra} == {0, 1}
    assert [_bare_edges(frame) for frame in frames] == [[]] * len(frames)
    # On the photos themselves they stand all over the place.
    drawn = np.array([_figure(int(key.split("-")[1])) for key in run.extra])
    assert np.ptp(drawn, axis=0).max() > 0.03


def test_without_the_model_the_film_is_as_it_was_and_one_line_says_so(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = _made(tmp_path / "without", library, outbound_trap)
    before = _made(tmp_path / "before", library, outbound_trap, _NEVER_LOOKED)

    assert film.result.output.count("No run of one person") == 1
    assert film.plan == before.plan and not _runs(film)
    assert stretches_apart(film.film, before.film, by=4) == []


def test_a_store_that_cannot_be_written_costs_the_film_nothing(
    tmp_path, library, outbound_trap: OutboundTrap
):
    film = _made(tmp_path, library, outbound_trap, _MODEL, _FULL_DISK)

    assert film.result.output.count("Outlines can't be saved") == 1
    assert len(_runs(film)) == 1
