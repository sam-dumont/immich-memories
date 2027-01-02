"""What the film tests of themed moments share: a month with a subject its captions come back to."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

import pytest

from immich_memories.analysis.dynamic.passages import in_place
from immich_memories.analysis.dynamic.units import GROUP, Passage, Unit
from immich_memories.analysis.structure.group_material import THEMES
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import LIBRARY
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import (
    _FPS,
    COLOURS,
    FilmSlice,
    _frames,
    colour_share,
    make_film,
    slice_library,
    with_ready,
)

# These days follow each other in the cut. The 16th and 17th share an outing across midnight.
# Include the 15th so there are three separate moments to show by the last lake shot.
_LAKE_DAYS = ("2025-07-15", "2025-07-16", "2025-07-17", "2025-07-18")
_MONTH = (
    "--memory-type", "monthly_highlights", "--year", "2025", "--month", "7",
    "--duration", "90", "--include-photos", "--orientation", "portrait",
)  # fmt: skip
# Fades overlap neighbouring shots, so a shorter cut fits the same stretch of the month.
_FADES = ("--transition", "smart", "--duration", "80")
_LAKE = "a kayak on a lake beside a jetty"
_CAPTIONS = {
    picture.asset_id: _LAKE if picture.local_at[:10] in _LAKE_DAYS else f"scene {n}"
    for n, picture in enumerate(LIBRARY)
}
# WHY: the fixture tier describes nothing, and a caption model is no part of these films. The bank
# answers as it does for a library a caption model has read, and two pictures the test names look
# alike by 0.8, as an encoder says of two views of one scene.
_SAID = """
import json
import os
from dataclasses import replace
import numpy as np
from immich_memories.analysis.structure import extra_pictures

_bank = extra_pictures.AssetAnnotationFactRepository


class _Described(_bank):
    def facts_for(self, asset_ids):
        said = json.loads(os.environ["FEATURE_CAPTIONS"])
        batch = super().facts_for(asset_ids)
        return replace(
            batch,
            facts=tuple(replace(row, description=said.get(row.asset_id)) for row in batch.facts),
        )


extra_pictures.AssetAnnotationFactRepository = _Described
_shown = extra_pictures.PicturesShown


class _Alike(_shown):
    def __init__(self, thumbnail_hash, _scene_print, *rest):
        scenes = {
            key: np.array([0.8**0.5, *(0.2**0.5 * (n == m) for m in range(2))])
            for n, key in enumerate(json.loads(os.environ["FEATURE_ALIKE"]))
        }
        super().__init__(thumbnail_hash, scenes.get, *rest)


extra_pictures.PicturesShown = _Alike
"""


def _library_says(
    outbound_trap: OutboundTrap, captions, alike=(), *, square: bool = False
) -> dict[str, str]:
    said = {"FEATURE_CAPTIONS": json.dumps(captions), "FEATURE_ALIKE": json.dumps(alike)}
    # WHY: the square film's carousel can exceed Auto's time budget on the test runner.
    if square:
        said["IMMICH_MEMORIES_EFFECTS__LEVEL"] = "medium"
    return outbound_trap.env() | said


_DESCRIBED = with_ready(THEMES) + _SAID

Film = Callable[..., FilmSlice]


@contextmanager
def films_of_a_month(
    tmp_path_factory: pytest.TempPathFactory, fake: FakeImmichServer, trap: OutboundTrap
) -> Iterator[Film]:
    """One film of the month per way to ask for it."""
    made: dict[tuple[str, ...], FilmSlice] = {}
    libraries = ExitStack()

    def of(
        *args: str,
        themes: bool = True,
        captions: bool = True,
        alike: tuple[str, ...] = (),
        music: Path | None = None,
    ) -> FilmSlice:
        key = (*args, str(themes), str(captions), *alike, str(music))
        if key not in made:
            root = tmp_path_factory.mktemp("themes")
            server = libraries.enter_context(slice_library(root, fake))
            made[key] = make_film(
                root, server, *_MONTH, *args,
                effects=_DESCRIBED if themes else _SAID, music=music,
                env=_library_says(trap, _CAPTIONS if captions else {}, alike, square="square" in args),
            )  # fmt: skip
        return made[key]

    with libraries:
        yield of


def _by_date(made: FilmSlice) -> list[str]:
    return [row["asset_id"] for row in made.cut["carriers"]]


def _seconds_in_order(made: FilmSlice) -> dict[str, float]:
    """When each still starts, one after the other as the plan has them. Two on one screen have
    half of it."""
    order = _by_date(made)
    for passage in made.plan.passages:
        order = in_place(order, passage) or pytest.fail("the plan names a shot the cut lacks")
    inside = {key for unit in made.plan.units if unit.kind == "group" for key in unit.chosen}
    stills = [key for key in order if key in COLOURS and key not in inside]
    frames, at, seconds = _frames(made.film), 0, {}
    for key in stills:
        at = next((n for n in range(at, len(frames)) if colour_share(frames[n], key) > 0.4), -1)
        assert at >= 0, f"{key} doesn't play in its place"
        seconds[key] = at / _FPS
    return seconds


def _group_of(made: FilmSlice, passage: Passage) -> Unit:
    """The group of a passage: beside one of its shots, or with one of its photos in it. No shot
    of the passage may be missing from both the film and its group."""
    [group] = [
        unit
        for unit in made.plan.units
        if unit.kind == GROUP and {unit.anchor, *unit.chosen} & set(passage.shots)
    ]
    assert set(group.chosen) <= {picture.asset_id for picture in group.pictures}
    assert set(passage.shots) <= set(_by_date(made))
    return group
