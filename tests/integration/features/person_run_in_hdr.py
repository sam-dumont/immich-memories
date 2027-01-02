"""What a film of one person through time is measured by in HDR: 10 bits, and their own colour."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np

from tests.e2e.fake_immich import FakeImmichServer, _add_gain_map
from tests.e2e.fake_library import HELD_PICTURES
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.cuts import story_of
from tests.integration.features.film_slice import FilmSlice
from tests.integration.features.group_films import _WITHOUT_OTHER_GROUPS, _span
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    assert_hdr,
    frame_at,
)
from tests.integration.features.hlg_days import as_hlg, hlg_days
from tests.integration.features.real_editor import library_with_held
from tests.integration.features.test_person_run_in_a_film import (
    _MODEL,
    _STANDING,
    _draw,
    _made,
    _runs,
    _taken,
)

_NOTHING = """
from immich_memories.analysis.dynamic import step

step._MAKERS = ()
"""
# Two more, starred, so that the film shows them on their own: one with a gain map, one without.
# The second one's day is one on which both that photo and a run have their place in the film.
_SECOND_DAY = "2025-11-20"
# How far the figure may be from its own colour, of 1024 codes.
_SAME = 8


@contextmanager
def library_in(
    transfer: str, root: Path, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    """The same photos, every other one with a gain map. The videos give the film its HDR,
    and are the same but for that."""
    videos = hlg_days(date(2025, 1, 11), 40)
    alone = tuple(
        replace(_taken(n), asset_id=f"alone-{n}", taken_at=day + "T16:00:00.000Z", is_favorite=True)
        for n, day in ((22, "2025-05-11"), (27, _SECOND_DAY))
    )
    held = (*HELD_PICTURES, *_STANDING, *alone, *videos)
    with library_with_held(root / "immich", fake_immich, held) as server:
        for picture in (*_STANDING, *alone):
            path = server.photo_paths[picture.asset_id]
            _draw(int(picture.asset_id.split("-")[1]), path)
            if _has_gain_map(picture.asset_id):
                _add_gain_map(path)
        with server.serving(as_hlg(root, videos, transfer)):
            yield server


def _has_gain_map(asset_id: str) -> bool:
    return int(asset_id.split("-")[1]) % 2 == 0


def assert_everybody_has_their_own_colour(
    tmp_path: Path, server: FakeImmichServer, outbound_trap: OutboundTrap, transfer: str
) -> None:
    film, plain = (
        # The videos fill a film of a minute, and leave no time for a run.
        _made(tmp_path / name, server, outbound_trap, _MODEL, effects, seconds=75, **HDR_OUTPUT)
        for name, effects in (("film", _WITHOUT_OTHER_GROUPS), ("plain", _NOTHING))
    )

    assert_hdr(film.film, transfer)
    assert_hdr(plain.film, transfer)
    alone = _alone(plain)
    [run] = _runs(film)
    starts, ends = _span(film, run)
    beat = (ends - starts) / run.beats
    entries = [*(row.enters for row in run.pictures), run.beats]
    seen = {
        row.asset_id: _figure_code(frame_at(film.film, starts + beat * (came + goes) / 2))
        for row, came, goes in zip(run.pictures, entries, entries[1:], strict=False)
    }
    print("on their own", alone, "in the run", seen)
    assert {_has_gain_map(key) for key in seen} == {True, False}
    assert set(alone) == {True, False}
    for key, code in seen.items():
        assert code is not None, key
        off = np.abs(code - alone[_has_gain_map(key)]).max()
        assert off <= _SAME, (key, code, alone)


def _alone(film: FilmSlice) -> dict[bool, np.ndarray]:
    """The figure's colour on the two photos the film shows on their own, by whether they have a
    gain map."""
    shots = story_of(film.home, str(film.cut["__run_id__"]))
    found = {}
    for row, shot in zip(film.cut["carriers"], shots, strict=True):
        if not row["asset_id"].startswith("alone-"):
            continue
        # Shots are listed in whole seconds, so look a little into it.
        code = _figure_code(frame_at(film.film, shot.at + 1 + (shot.seconds - 1) / 2))
        if code is not None:
            found.setdefault(_has_gain_map(row["asset_id"]), code)
    return found


def _figure_code(frame: np.ndarray) -> np.ndarray | None:
    """Y, Cb and Cr of the figure on a frame: nothing else on these photos is magenta."""
    figure = (frame[..., 1] > 560) & (frame[..., 2] > 560)
    return np.median(frame[figure], axis=0) if figure.mean() > 0.02 else None
