"""The render knows which photo it goes through before it crops it, from the plan the cut kept."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from immich_memories.analysis.dynamic.saved import keep_dynamic_plan
from immich_memories.analysis.dynamic.units import JOIN, DynamicPlan, Picture, Unit
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_dynamic import ready_for_its_joins
from immich_memories.processing.drawn_joins import COLOUR, OPENING
from tests.conftest import make_clip

ARCH = [[0.2, 0.6], [0.25, 0.2], [0.5, 0.1], [0.7, 0.3], [0.8, 0.6]]


def _join(outline, effect=OPENING):
    return Unit(
        JOIN, (Picture("arch"), Picture("sea")), effect=effect, options={"outline": outline}
    )


def _params(tmp_path, *units, **effects):
    keep_dynamic_plan(
        # WHY: the plan as a cut keeps it; which joins it has is what the finder's tests are for.
        lambda: SimpleNamespace(plan=lambda _cut: DynamicPlan(units, 0, 0.5)),
        lambda: None,
        tmp_path,
    )
    config = Config()
    config.effects.enabled = True
    for name, value in effects.items():
        setattr(config.effects, name, value)
    return GenerationParams(
        clips=[make_clip(key, duration=4) for key in ("arch", "sea")],
        output_path=tmp_path / "film.mp4",
        config=config,
        editorial_attempt_dir=tmp_path,
        editorial_render_timing={"policy": {}},
    )


def test_the_photo_the_film_goes_through_is_known_with_all_of_its_opening(tmp_path):
    ready = ready_for_its_joins(_params(tmp_path, _join(ARCH)))

    assert ready.openings == {"arch": (0.2, 0.1, 0.8, 0.6)}


@pytest.mark.parametrize("outline", [None, [], [[0.2]], [["a", 1]], "arch"])
def test_an_outline_that_cannot_be_read_leaves_the_photo_as_it_was(tmp_path, outline):
    assert ready_for_its_joins(_params(tmp_path, _join(outline))).openings == {}


def test_another_join_or_effects_switched_off_leave_the_photo_as_it_was(tmp_path):
    assert ready_for_its_joins(_params(tmp_path, _join(ARCH, COLOUR))).openings == {}
    off = _params(tmp_path, _join(ARCH), enabled=False)
    assert ready_for_its_joins(off).openings == {}
