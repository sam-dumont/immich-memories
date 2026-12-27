"""Every card the app draws can be measured over the film's pictures and as it was before."""

from __future__ import annotations

from types import SimpleNamespace

import cv2
import pytest
from scripts.card_samples import MEASURES, SAMPLES

from immich_memories.titles.generator import TitleScreenGenerator
from tests.e2e.fake_library import ALL_PICTURES


def test_whatever_the_generator_draws_is_measured_or_known_not_to_change():
    drawn = {name for name in vars(TitleScreenGenerator) if name.startswith("generate_")}

    assert set(MEASURES) == drawn
    assert set(SAMPLES) == {sample for sample in MEASURES.values() if sample}


@pytest.mark.parametrize("name", SAMPLES)
def test_a_card_is_drawn_both_ways_at_the_size_asked(tmp_path, name):
    stills = [p.source for p in ALL_PICTURES if p.source.suffix == ".jpg"][:2]
    sizes = []
    for at, draw in enumerate(SAMPLES[name]):
        (folder := tmp_path / str(at)).mkdir()
        film = cv2.VideoCapture(
            str(
                draw(
                    SimpleNamespace(
                        pictures={path.stem: path for path in stills},
                        canvas=(320, 180),
                        hdr=False,
                        hardware=False,
                        folder=folder,
                    )
                )
            )
        )
        sizes.append([int(film.get(what)) for what in (3, 4, cv2.CAP_PROP_FRAME_COUNT)])

    over_pictures, before = sizes
    assert over_pictures == before
    assert over_pictures[:2] == [320, 180]
    assert over_pictures[2] > 30
