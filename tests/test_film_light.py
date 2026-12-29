"""What darkens or lifts a picture leaves the same light in an HDR film as in an ordinary one."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.processing.film_light import as_film, as_video, darker

# BT.2408: where an ordinary film's white lies in each, as shares of the range.
_WHITE = {"pq": 0.581, "hlg": 0.75}


def _pq_nits(code: np.ndarray) -> np.ndarray:
    """SMPTE ST 2084, written out here so the module isn't checked against itself."""
    power = np.asarray(code, float) ** (32 / 2523)
    light = np.maximum(power - 3424 / 4096, 0) / (2413 / 128 - 2392 / 128 * power)
    return 10_000 * light ** (16384 / 2610)


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
def test_ordinary_white_is_reference_white_in_an_hdr_film(transfer):
    assert as_film(np.array([1.0]), transfer)[0] == pytest.approx(_WHITE[transfer], abs=0.002)


@pytest.mark.parametrize("transfer", [None, "none", "pq", "hlg"])
def test_values_come_back_as_they_were(transfer):
    video = np.linspace(0, 1, 41)

    assert as_video(as_film(video, transfer), transfer) == pytest.approx(video, abs=0.002)


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
def test_a_colour_lighter_than_white_stays_the_same_colour(transfer):
    sand = np.array([[[1.5, 1.2, 0.9]]])

    assert as_video(as_film(sand, transfer), transfer) == pytest.approx(sand / 1.5, abs=0.002)


@pytest.mark.parametrize("kept", [0.4, 0.77, 0.95])
def test_a_share_of_a_pq_value_leaves_the_light_it_leaves_on_an_ordinary_screen(kept):
    code = np.array([0.3, 0.45, 0.581, 0.75])

    left = _pq_nits(darker(code, kept, "pq")) / _pq_nits(code)

    assert left == pytest.approx(np.full(4, kept**2.2), abs=0.02)


@pytest.mark.parametrize("transfer", [None, "none", "hlg"])
def test_ordinary_and_hlg_films_keep_the_share_itself(transfer):
    assert darker(np.array([0.2, 0.9]), 0.5, transfer) == pytest.approx([0.1, 0.45])
