"""Somebody walks out of one video of the film into the next one, in the finished file."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.processing.drawn_joins import CARRY_ON
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.film_slice import make_film, with_ready
from tests.integration.features.walk_films import (
    _ASKED,
    _CAPTIONS,
    _MODELS,
    _NOBODY_LOOKS,
    _WALKS,
    _change,
    _figures,
    _joins,
)

pytestmark = [
    pytest.mark.fake_immich_only("films a fake Immich of its own"),
    pytest.mark.feature("render.found-joins"),
]


# A machine with no graphics card and no language model, and what this one has.
_PLAIN_MACHINE = {
    "IMMICH_MEMORIES_TIER": "basic",
    "IMMICH_FORCE_CPU": "1",
    "IMMICH_MEMORIES_HARDWARE__ENABLED": "false",
    "IMMICH_MEMORIES_LLM__ENABLED": "false",
}


@pytest.mark.parametrize(
    ("walks", "machine"),
    [((_WALKS, 2), {}), ((_WALKS, 1), _PLAIN_MACHINE), ((_WALKS, 0), {})],
    ids=["both-starred", "one-starred-no-gpu-no-llm", "no-star"],
    indirect=["walks"],
)
def test_they_walk_on_into_the_next_video_and_the_film_keeps_its_length(
    tmp_path, walks, outbound_trap: OutboundTrap, machine
):
    env = outbound_trap.env() | machine
    film, plain = (
        make_film(tmp_path / name, walks, *_ASKED, effects=_CAPTIONS + _MODELS + more, env=env)
        for name, more in (("film", ""), ("plain", _NOBODY_LOOKS))
    )

    joins = [join.chosen for join in _joins(film)]
    # The same shots, in the same order and as long as without it.
    assert [(row["asset_id"], row["seconds"]) for row in film.cut["carriers"]] == [
        (row["asset_id"], row["seconds"]) for row in plain.cut["carriers"]
    ]
    shots = [(row["asset_id"], row["seconds"]) for row in film.cut["carriers"]]
    said = [line for line in film.result.output.splitlines() if "walk on" in line]
    assert joins == [("walk-brick", "walk-snow")], (shots, said)
    assert abs(film.seconds - plain.seconds) < 0.05
    frames, both = _change(film)
    # One scene goes over into the other in a third of a second or more, and in one go.
    assert len(both) >= 10 and both[-1] - both[0] < 45, both
    # A straight cut never shows the two walls together: without this the check says nothing.
    assert len(_change(plain)[1]) < 3
    around = [_figures(frame) for frame in frames[both[0] - 10 : both[-1] + 10]]
    assert {len(figures) for figures in around} == {1}, [len(figures) for figures in around]
    boxes = np.array([figures[0] for figures in around]) / (180, 320, 180, 320)
    tops, tall = boxes[:, 1], boxes[:, 3]
    assert np.abs(np.diff(tops)).max() < 0.02 and np.abs(np.diff(tall)).max() < 0.03, boxes


@pytest.mark.parametrize("walks", [(_WALKS, 2)], ids=["both-starred"], indirect=True)
def test_without_the_models_the_film_is_as_it_was_and_one_line_says_so(
    tmp_path, walks, outbound_trap: OutboundTrap
):
    film, plain = (
        make_film(
            tmp_path / name,
            walks,
            *_ASKED,
            effects=with_ready(CARRY_ON) + _CAPTIONS + more,
            env=outbound_trap.env(),
        )
        for name, more in (("without", ""), ("plain", _NOBODY_LOOKS))
    )

    assert not _joins(film) and film.plan == plain.plan
    assert film.result.output.count("Nobody walks on into another video") == 1
    assert not _change(film)[1]
