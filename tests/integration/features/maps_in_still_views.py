"""With `title_screens.animated_background: false`, or `preset: fast` that sets it, a trip's maps
stand still: the three satellite views they were before maps looked like paper.

What they looked like then is in `fixtures/maps/still_views.npz`: the same films, made by the
version before the paper maps, small and in the film's own codes. One array for each kind of film,
with the views of the opening map first and then where the next two maps land.
"""

from __future__ import annotations

import subprocess
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from tests.e2e.fake_immich import FakeImmichServer
from tests.features.cli_harness import (
    _SCRIPTED_SELECTION,
    RUN_ID,
    OutboundTrap,
    UserHome,
    basic_config,
    films_under,
)
from tests.integration.features.cuts import Shot, story_of
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    PQ,
    STANDARD,
    assert_hdr,
    assert_standard,
    flat_hlg_video,
    hdr_library,
)
from tests.integration.features.real_editor import SERVED, library_with_held, run
from tests.integration.features.trip_maps import TILES_FROM_HERE, tile_server

_BEFORE = Path(__file__).parents[2] / "fixtures/maps/still_views.npz"
_NAMES = {STANDARD: "standard", PQ: "pq", HLG: "hlg"}
_WIDE, _HIGH = 160, 90
# Light and dark by turns: a view of another place, or one that moves, is another picture.
_SQUARES = (40, 60, 50), (200, 210, 190)
# A minute still has several maps, and each second of one costs as much as in a long film.
_SHORT = ("--duration", "60")
# Of 1024 codes, on average over a frame: what two encoders make of the same picture.
_SAME = 8
# Between two shots there is a map when the film shows neither for this long: a card is shorter.
_A_MAP = 4.0


either_setting = pytest.mark.parametrize(
    "asked",
    [{"title_screens": {"animated_background": False}}, {"preset": "fast"}],
    ids=["still backgrounds", "preset fast"],
)


def assert_a_map_is_the_still_one_it_was(
    root: Path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
    transfer: str,
    asked: dict[str, Any],
) -> None:
    film, shots = _trip_film(root, fake_immich, outbound_trap, transfer, asked)

    assert_standard(film) if transfer == STANDARD else assert_hdr(film, transfer)
    before = np.load(_BEFORE)[_NAMES[transfer]].astype(int)
    for second, view in zip(_views(shots), before, strict=True):
        now, later = (_small(film, second + more) for more in (0, 0.3))
        apart, moved = np.abs(now - view).mean(), np.abs(now - later).mean()
        said = f"{transfer} at {second:.1f} s: {apart:.1f} codes from before, moves by {moved:.1f}"
        print(said)
        assert max(apart, moved) <= _SAME, said


def _trip_film(
    root: Path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
    transfer: str,
    asked: dict[str, Any],
) -> tuple[Path, tuple[Shot, ...]]:
    grey = root / "grey.mov"
    flat_hlg_video(grey, 500, 500)
    # In HLG the videos alone say what kind of HDR the film is.
    library = library_with_held(root / "immich", fake_immich) if transfer == HLG else None
    with (
        library or hdr_library(root, fake_immich) as server,
        server.serving({key: grey for key, picture in SERVED.items() if picture.is_video}),
        tile_server(*_SQUARES) as tiles,
    ):
        user = UserHome(root / "home", extra_env=tuple(outbound_trap.env().items()))
        config = basic_config(server.base_url, server.api_key, user)
        user.write_config(config | {"network": {"map_tiles": True}} | asked)
        trip = ("--memory-type", "trip", "--year", "2025", "--trip-index", "1", *_SHORT)
        made = run(
            user, "generate", *trip, "--no-music", "--include-photos",
            child=TILES_FROM_HERE + _SCRIPTED_SELECTION,
            env=tiles | ({} if transfer == STANDARD else HDR_OUTPUT),
        )  # fmt: skip
        assert made.returncode == 0, made.explain()
        [film] = films_under(user.videos)
        return film, story_of(user, RUN_ID.findall(made.output + str(film))[-1])


def _views(shots: tuple[Shot, ...]) -> list[float]:
    """A second in each view of the opening map, then one where each of the next two has landed."""
    # A map holds two seconds where it lands, and the shot comes up over the last half of one. The
    # story counts whole seconds: the first shot begins up to one after its `at`.
    first = shots[0].at
    later = [
        after.at - 1.2
        for before, after in pairwise(shots)
        if after.at - before.at - before.seconds >= _A_MAP
    ]
    return [first / 8, first / 2 + 0.2, first - 0.4, *later[:2]]


def _small(film: Path, second: float) -> np.ndarray:
    command = ["ffmpeg", "-v", "error", "-ss", f"{second:.3f}", "-i", str(film), "-frames:v", "1"]
    command += ["-vf", f"scale={_WIDE}:{_HIGH}:flags=area", "-pix_fmt", "yuv444p10le"]
    raw = subprocess.run([*command, "-f", "rawvideo", "-"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, "<u2").reshape(3, _HIGH, _WIDE).astype(int)
