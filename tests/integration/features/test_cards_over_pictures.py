"""Cards over the film's own pictures, read in the frames of films `generate` made whole.

The production editor cuts a year of the fixture library, the render draws it, and the film files
are decoded. No check looks inside the run, so a step that loses the look on the
way fails here: white or black before, in or after a card, a card that isn't over the shots
beside it, two faces in one frame, a re-render that differs.

The same cut with effects off is the measure. It dips to white around each card at the very
instants the film with effects goes through a blur, which says where the cards are.
"""

from __future__ import annotations

import json
import math
from functools import partial
from pathlib import Path

import cv2
import numpy as np
import pytest

from immich_memories.ending_timing import ENDING_SECONDS
from immich_memories.processing.soft_focus import blurred
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import ALL_PICTURES
from tests.features.cli_harness import OutboundTrap, UserHome
from tests.integration.features.card_films import (
    EARLIER,
    MONTHS,
    RENDER,
    YEAR,
    Seen,
    assert_over_their_pictures,
    cards_of,
    home_with_months,
    rendered_again,
)
from tests.integration.features.cuts import story_of
from tests.integration.features.real_editor import _REAL_EDITOR, EditedFilm, generate, run
from tests.integration.features.scripted_preparation import _SCRIPTED_PREPARATION, NO_GROUPS

pytestmark = pytest.mark.fake_immich_only("films a fake Immich of its own")


@pytest.fixture(scope="module")
def home(tmp_path_factory, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap):
    root = tmp_path_factory.mktemp("cards")
    with home_with_months(root, fake_immich, outbound_trap) as made:
        yield made


@pytest.fixture(scope="module")
def year(home: UserHome) -> EditedFilm:
    # WHY: a sliding pair or closing wall can lengthen the cut. Only the cards and joins
    # should differ from the plain film that tells us where to look for each card.
    runner = partial(run, child=NO_GROUPS + _REAL_EDITOR)
    return generate(
        home, "--memory-type", "year_in_review", "--year", YEAR, "--duration", "60", *RENDER,
        runner=runner,
    )  # fmt: skip


@pytest.fixture(scope="module")
def film(year: EditedFilm) -> Seen:
    return Seen.of(year.film)


@pytest.fixture(scope="module")
def plain(home: UserHome, year: EditedFilm) -> Seen:
    """The same cut with effects off: today's film, white around its cards."""
    return Seen.of(rendered_again(home, year.run_id, IMMICH_MEMORIES_EFFECTS__LEVEL="off"))


@pytest.mark.feature("titles.over-pictures")
def test_month_cards_lie_over_the_pictures_beside_them(year: EditedFilm, film: Seen, plain: Seen):
    assert len(film.frames) == len(plain.frames), "the look must not move the film's timing"
    cards = cards_of(plain)

    assert len(cards) == len(MONTHS)  # one for each month after the first
    screens = {len(row.get("slot") or ()) for row in year.carriers}
    assert 2 in screens, "the cut has no shared screen beside a card"
    assert_over_their_pictures(film, cards)


def test_no_frame_of_the_film_is_white_or_black(film: Seen, plain: Seen):
    assert plain.empty(), "the film without effects has white frames, or this finds none"
    assert film.empty() == []


def test_the_title_comes_into_focus_and_the_ending_goes_out_of_it(film: Seen):
    second = round(film.fps)
    assert all(film.is_a_picture(i) for i in range(3 * second))
    assert film.detail(second) < 0.8 * film.detail(4 * second)

    last = len(film.frames) - 1
    assert all(film.is_a_picture(i) for i in range(last - 3 * second, last + 1))
    assert film.detail(last) < 0.6 * film.detail(last - 3 * second)
    # The last picture stands sharp for a moment first, and ends a quarter darker, never black.
    start = last + 1 - round(ENDING_SECONDS * second)
    assert film.detail(start + second // 2) > 0.9 * film.detail(start)
    assert 0.65 < film.frames[last].mean() / film.frames[start].mean() < 0.85


@pytest.mark.feature("titles.over-pictures")
def test_a_face_never_mixes_with_the_next_one(
    home: UserHome, year: EditedFilm, film: Seen, plain: Seen
):
    served = {picture.asset_id: picture for picture in (*ALL_PICTURES, *EARLIER)}
    kept = [served[row["asset_id"]] for row in year.carriers]
    faces = [
        after
        for after in range(1, len(kept))
        if kept[after].people and kept[after - 1].people
        if kept[after].taken_at[:7] == kept[after - 1].taken_at[:7]
    ]
    assert faces, [picture.asset_id for picture in kept]
    join = round(story_of(home, year.run_id)[faces[0]].at * film.fps)

    def largest_step(seen: Seen) -> float:
        window = seen.frames[join - round(seen.fps) : join + 2 * round(seen.fps)].astype(int)
        whole = np.abs(window[-1] - window[0]).mean()
        return float(np.abs(np.diff(window, axis=0)).mean((1, 2)).max() / whole)

    assert largest_step(plain) < 0.3, "without effects the two faces fade into each other"
    assert largest_step(film) > 0.6


def test_a_re_render_of_the_cut_draws_the_same_cards(home: UserHome, year: EditedFilm, film: Seen):
    again = Seen.of(rendered_again(home, year.run_id))

    assert again.frames.shape == film.frames.shape
    apart = np.abs(again.frames.astype(int) - film.frames)
    assert apart.max() == 0, f"{apart.max()} levels, {(apart > 0).mean():.2%} of the pixels"


# WHY: the photos the app draws for a film are scratch it clears. Where one is in the film can only
# be told against its own file, so a copy of each shot stays as the film plays it.
_KEEP_SHOTS = """
import json as _json
import os as _os
import shutil as _shutil
from pathlib import Path as _Path

from immich_memories.processing import assembly_engine as _engine

_played = _engine.with_spare_pictures


def _kept(*args):
    clips, rows = _played(*args), []
    folder = _Path(_os.environ["FEATURE_SHOTS"])
    for number, clip in enumerate(clips):
        rows.append({"card": clip.is_title_screen, "photo": clip.is_photo, "alone": not clip.cells})
        rows[-1] |= {"starts": clip.input_seek, "seconds": clip.duration, "file": f"{number}.mp4"}
        _shutil.copyfile(clip.path, folder / rows[-1]["file"])
    (folder / "shots.json").write_text(_json.dumps(rows))
    return clips


_engine.with_spare_pictures = _kept
"""


def _zoom(first: np.ndarray, second: np.ndarray) -> float:
    """How much larger the second frame shows the same scene, in thousandths. The band the words
    stand in is left out, and the edges, which look different in a blur."""
    pair = []
    for frame in (first, second):
        soft = cv2.GaussianBlur(frame, (0, 0), 4).astype(np.float32)
        pair.append((soft - soft.mean()) / (soft.std() + 1e-3))
    height, width = first.shape
    edge = height // 10
    around = np.zeros((height, width), np.uint8)
    around[edge:-edge, edge:-edge] = 255
    around[int(height * 0.36) : int(height * 0.64)] = 0
    enough = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 80, 1e-6)
    start = np.eye(2, 3, dtype=np.float32)
    _, moved = cv2.findTransformECC(*pair, start, cv2.MOTION_AFFINE, enough, around, 5)
    return 1000 * (np.sqrt(abs(np.linalg.det(moved[:, :2]))) - 1)


def _off_its_own_move(film: Seen, photo: Seen, starts: int, card: range, *, leaves: bool) -> float:
    """How far a photo ever is from where its one move has it, in thousandths of its size, from a
    second before the card it goes into to the last it shows there, or the same out of a card.

    `starts` is the frame of its file at the edge of the card. Each frame of the film is held
    against the photo's own at that instant, as far out of focus."""
    second, length = round(film.fps), len(card)
    read = card.start if leaves else card.stop

    def own(at: int, edge: int) -> np.ndarray:
        return photo.frames[at - edge + starts]

    def apart(edge: int) -> float:
        side = -1 if leaves else 1
        sharp = (read + side * round(away * second) for away in (0.6, 0.9, 1.2))
        return sum(
            float(np.abs(film.frames[at].astype(int) - own(at, edge)).mean()) for at in sharp
        )

    # Where the card was read in the other film is a frame or two out: the sharp frames tell.
    edge = min(range(read - 4, read + 5), key=apart)
    if leaves:
        frames = range(edge - second, edge + round(0.3 * length), 3)
        soft = {at: _eased((at - edge + 16) / 18) for at in frames}
    else:
        frames = range(edge - length + math.ceil(0.68 * length) + 1, edge + second, 3)
        soft = {at: 1 - _eased((at - edge + 16) / 16) for at in frames}
    return max(
        abs(_zoom(blurred(own(at, edge), soft[at]) if soft[at] else own(at, edge), film.frames[at]))
        for at in frames
    )


def _eased(way: float) -> float:
    way = min(1.0, max(0.0, way))
    return way * way * (3 - 2 * way)


@pytest.mark.feature("titles.over-pictures")
@pytest.mark.parametrize("machine", [{}, {"IMMICH_FORCE_CPU": "1"}], ids=["any", "no-gpu"])
def test_a_photo_makes_one_move_from_its_first_frame_to_its_last_whatever_lies_over_it(
    home: UserHome, year: EditedFilm, plain: Seen, tmp_path: Path, machine: dict[str, str]
):
    """It never turns back, jumps or stands still in the blur or under the card, alone or beside
    another. On a screen its photos fill, so that nothing stands beside them."""
    env = machine | {
        "IMMICH_MEMORIES_DEFAULTS__SCALE_MODE": "crop",
        "FEATURE_SHOTS": str(tmp_path),
    }
    seen = Seen.of(
        rendered_again(home, year.run_id, child=_KEEP_SHOTS + _SCRIPTED_PREPARATION, **env),
        width=480,
    )
    assert len(seen.frames) == len(plain.frames)
    shots = json.loads((tmp_path / "shots.json").read_text())
    between = [n for n, shot in enumerate(shots) if shot["card"] and 0 < n < len(shots) - 1]
    length = 2 * round(seen.fps)
    speeds, shared, off = [], [], {}
    for (first, last), place in zip(cards_of(plain), between, strict=True):
        cut = round((first + last - length) / 2)
        for number, leaves in ((place - 1, True), (place + 1, False)):
            shot = shots[number]
            if not shot["photo"]:
                continue
            photo = Seen.of(tmp_path / shot["file"], width=480)
            if shot["alone"]:
                steps = [
                    _zoom(photo.frames[at], photo.frames[at + 6])
                    for at in range(6, len(photo.frames) - 12, 6)
                ]
                speeds.append(float(np.median(steps)))
                assert all(step * speeds[-1] > 0 for step in steps), f"shot {number}: {steps}"
            else:
                shared.append(number)
                moves = [
                    float(np.abs(np.subtract(a, b, dtype=float)).mean())
                    for a, b in zip(photo.frames, photo.frames[6:], strict=False)
                ]
                needed = round((shot["starts"] + shot["seconds"] + 1.3) * seen.fps)
                assert len(photo.frames) >= needed, "a shared screen ends before its card lets go"
                assert min(moves[:needed]) > 0, "a shared screen stands still"
            at_edge = shot["starts"] + (shot["seconds"] if leaves else 0.0)
            off[number, "into" if leaves else "out of"] = round(
                _off_its_own_move(
                    seen, photo, round(at_edge * seen.fps), range(cut, cut + length), leaves=leaves
                ),
                1,
            )
    assert shared, "no card stands beside photos that share a screen"
    assert min(speeds) < -5 and max(speeds) > 5, f"one zooms out and one zooms in: {speeds}"
    # WHY 5: frames this small and this far out of focus read up to 4 off where they are. A card on
    # a second drawing of the photo, at another speed, is 14 to 115 off.
    assert max(off.values()) < 5, off


def test_a_tall_re_render_on_the_cpu_goes_through_no_colour(home: UserHome, year: EditedFilm):
    """The title is the same on every machine: the first picture comes into focus under it."""
    tall = Seen.of(
        rendered_again(home, year.run_id, "--orientation", "portrait", IMMICH_FORCE_CPU="1")
    )

    assert tall.frames.shape[1] > tall.frames.shape[2]
    assert tall.empty() == []
    opening = [tall.detail(i) for i in range(4 * round(tall.fps))]
    assert np.diff(opening).max() < 0.35 * (max(opening) - min(opening)), "the picture jumps"
