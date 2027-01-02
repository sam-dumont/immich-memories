"""Which two photos of a film the opening in the first one leads through, and why it is refused."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest

from immich_memories.analysis.dynamic.context import FilmContext
from immich_memories.analysis.dynamic.cost import Level
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.finds import Box, FoundJoin
from immich_memories.analysis.dynamic.opening_finder import OpenedPhoto, goes_through
from immich_memories.analysis.runtime.photo_eyes import opened_photo
from immich_memories.photos.openings import opening_on
from immich_memories.processing.drawn_joins import OPENING
from tests.drawn_openings import HIGH, WIDE, arch, grain, through, view

DAY = datetime(2030, 6, 1, 12)
FILM = FilmContext(Path(), "year_in_review", ())
IN_THE_ARCH: Box = (0.4, 0.3, 0.6, 0.6)
BESIDE_IT: Box = (0.88, 0.5, 0.99, 0.95)
ARCH = through(arch(), view())


def _finds(
    first: np.ndarray | None,
    second: np.ndarray | None,
    people: Sequence[Box] | None = (),
    **later,
) -> list[FoundJoin]:
    shots = (
        CutShot("first", 4.0, overlap_after=0.0, taken_at=DAY),
        CutShot("second", 4.0, overlap_after=0.0, **{"taken_at": DAY + timedelta(days=9)} | later),
    )
    pictures: Mapping[str, np.ndarray | None] = {"first": first, "second": second}

    def photo(key: str) -> OpenedPhoto | None:
        picture = pictures[key]
        return None if picture is None else OpenedPhoto(picture, lambda: people)

    return list(goes_through(FILM)(SettledCut(shots, 7.5, look=lambda _key: None, photo=photo)))


def test_an_arch_onto_the_sea_goes_into_a_photo_with_a_horizon():
    [join] = _finds(ARCH, view(horizon=0.42), people=[BESIDE_IT])

    assert (join.before, join.after, join.kind) == ("first", "second", OPENING)
    assert join.marks["horizon"] == pytest.approx([0.46, 0.46], abs=0.01)
    assert join.marks["next_horizon"] == pytest.approx([0.42, 0.42], abs=0.01)
    assert join.marks["people"] == [pytest.approx(BESIDE_IT)]


@pytest.mark.parametrize(
    ("most", "canvas", "opened"),
    [
        (Level.LIGHT, (1920, 1080), 0),
        (Level.MEDIUM, (1920, 1080), 2),
        (Level.MEDIUM, (3840, 2160), 0),
        (Level.HEAVY, (3840, 2160), 2),
    ],
)
def test_photos_are_only_looked_at_for_a_machine_that_gets_the_join(most, canvas, opened):
    """A film that can't have this join at its resolution doesn't pay for the search."""
    shots = (
        CutShot("first", 4.0, overlap_after=0.0, taken_at=DAY),
        CutShot("second", 4.0, overlap_after=0.0, taken_at=DAY + timedelta(days=9)),
    )
    looked_at = []

    def photo(key: str) -> OpenedPhoto:
        looked_at.append(key)
        return OpenedPhoto(ARCH if key == "first" else view(), lambda: ())

    film = replace(FILM, ceiling=lambda: most, canvas=canvas)
    found = list(goes_through(film)(SettledCut(shots, 7.5, look=lambda _key: None, photo=photo)))

    assert len(looked_at) == opened and len(found) == opened // 2


def test_the_plan_keeps_the_outline_closely_with_few_points():
    [join] = _finds(ARCH, view())

    kept, drawn = (np.zeros((HIGH, WIDE), np.uint8) for _ in range(2))
    for picture, outline in ((kept, np.array(join.marks["outline"])), (drawn, arch())):
        cv2.fillPoly(picture, [np.round(outline * [WIDE, HIGH]).astype(np.int32)], 1)
    assert (kept & drawn).sum() / (kept | drawn).sum() > 0.985
    seen = opening_on(ARCH)
    assert seen is not None and len(join.marks["outline"]) < len(seen.outline) / 3


def _without_a_sill() -> np.ndarray:
    picture = through(np.array([[0.3, 0.9], [0.3, 0.12], [0.74, 0.12], [0.74, 0.9]]), view())
    floor = round(0.8 * HIGH)
    picture[floor:] = grain(np.full((HIGH - floor, WIDE, 3), (120, 130, 140), np.float32))
    return picture


def _leaves() -> np.ndarray:
    spots = np.random.default_rng(2).integers(90, 256, (HIGH // 12, WIDE // 12, 3), np.uint8)
    return cv2.resize(spots, (WIDE, HIGH), interpolation=cv2.INTER_NEAREST)


@pytest.mark.parametrize(
    ("first", "second", "more"),
    [
        pytest.param(view(), view(), {}, id="no opening"),
        pytest.param(through(arch(), _leaves()), view(), {}, id="no line seen through it"),
        pytest.param(ARCH, _leaves(), {}, id="no line on the next photo"),
        pytest.param(_without_a_sill(), view(), {}, id="no clear lower edge"),
        pytest.param(ARCH, view(), {"people": [IN_THE_ARCH]}, id="somebody in the opening"),
        pytest.param(ARCH, view(), {"people": None}, id="nobody can say who is in it"),
        pytest.param(ARCH, view(), {"taken_at": DAY}, id="the same scene"),
        pytest.param(ARCH, view(), {"moving": True}, id="a video comes next"),
        pytest.param(None, view(), {}, id="the first photo can't be read"),
        pytest.param(ARCH, None, {}, id="the next photo can't be read"),
    ],
)
def test_when_one_thing_is_missing_the_film_cuts_there(first, second, more):
    assert _finds(first, second, **more) == []


def test_without_the_model_nobody_can_say_who_is_on_a_photo(tmp_path):
    _, preview = cv2.imencode(".jpg", ARCH)

    photo = opened_photo(preview.tobytes(), tmp_path / "missing.onnx")

    assert photo is not None and photo.picture.shape == ARCH.shape
    assert photo.people() is None


def test_a_preview_that_cannot_be_read_is_no_photo(tmp_path):
    assert opened_photo(b"not a picture", tmp_path / "missing.onnx") is None
