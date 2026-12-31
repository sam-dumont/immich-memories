"""The films that go through the arch on one photo into the next photo, and what they are checked for.

Two photos drawn for this follow each other in a month of a few others: a dark wall with an arch
onto the sea, and another sea under an evening sky. The film is a whole `generate`, which finds the
join itself. Only the outline model is a stand-in: it looks at the photo it is given.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

from immich_memories.processing.drawn_joins import OPENING
from tests.drawn_openings import SKY, arch, through, view
from tests.e2e.fake_immich import FakeImmichServer, _add_gain_map
from tests.e2e.fake_library import HOME, LIBRARY, Picture
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.cuts import story_of
from tests.integration.features.film_slice import FilmSlice, make_film, with_ready
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    PQ,
    STANDARD,
    assert_hdr,
    assert_standard,
    colour_of,
    frames_of,
    hlg_video,
    light_of,
    share_of,
)
from tests.integration.features.real_editor import library_with_held
from tests.walking_figures import figure_on

ASKED = (
    *("--start", "2025-03-01", "--end", "2025-03-31", "--include-photos"),
    *("--duration", "40", "--orientation", "portrait"),
)
# The film's shape, so both fill the frame however the film fits its photos. The film's own size
# is a phone screen's too, and a picture of that size is left out as a screenshot.
_SIZE = (1116, 1984)
# As a phone takes it upright: a film has to cut something off its sides.
PHONE = (1488, 1984)
# The evening's sky and sea, and the wall around the arch, in RGB.
_EVENING, _DEEP, WALL = (250, 190, 110), (70, 50, 105), (26, 24, 22)
_EVENING_HORIZON = 0.42
# The sky through the arch, in RGB too.
DAY = SKY[::-1]
# WHY: the outline model is a download no test machine has. This one finds a figure by its colour,
# on the photo the app hands it.
MODEL = (
    with_ready(OPENING)
    + """
from immich_memories.photos import body_model as _body_model
from tests.walking_figures import FindsTheFigure as _FindsTheFigure


class _Sees:
    def seen(self, picture):
        return _FindsTheFigure().people(picture[..., ::-1])


_body_model.BodyModel.open = classmethod(lambda _cls, _path: _Sees())
"""
)
# WHY: the join is heavy, so a film has it with the gpu tier. That tier's own models are downloads
# no test machine has; the film prepares as on `basic`.
ALLOWS_IT = """
from immich_memories.config.tiers import TIERS

TIERS["gpu"] = TIERS["basic"]
"""
NOBODY_LOOKS = """
from immich_memories.analysis.dynamic import found_joins as _found_joins

_found_joins._FINDERS = {}
"""
# Only the join through the opening, so that a film without it has no other join in its place.
NO_OTHERS = """
from immich_memories.analysis.dynamic import found_joins as _only, step as _step

_step._MAKERS = (_only.found_joins,)
"""
HEAVY_ONES = {"IMMICH_MEMORIES_TIER": "gpu"}
NO_HDR = {"IMMICH_MEMORIES_OUTPUT__HDR_MODE": "sdr"}
# Whatever graphics chip this machine has, and a machine with none and no language model.
THIS_MACHINE = HEAVY_ONES | {
    "IMMICH_MEMORIES_HARDWARE__ENABLED": "true",
    "IMMICH_MEMORIES_HARDWARE__BACKEND": "auto",
}
PLAIN_MACHINE = HEAVY_ONES | {
    "IMMICH_FORCE_CPU": "1",
    "IMMICH_MEMORIES_HARDWARE__ENABLED": "false",
    "IMMICH_MEMORIES_LLM__ENABLED": "false",
}


def _under(sky: tuple[int, int, int], ground: tuple[int, int, int]) -> np.ndarray:
    picture = view(horizon=_EVENING_HORIZON)
    line = round(_EVENING_HORIZON * len(picture))
    picture[:line], picture[line:] = sky[::-1], ground[::-1]
    return picture


def _somebody_in_it() -> np.ndarray:
    picture = through(arch(), view())
    figure_on(picture, 0.5, 0.3, 0.3, 0.2)
    return picture


ARCH, WITH_SOMEBODY, NEXT = through(arch(), view()), _somebody_in_it(), _under(_EVENING, _DEEP)
# So far to the right that a crop of the photo's middle cuts it off.
ASIDE = through(arch(left=0.3, right=0.93), view())
# Dark where the arch's view is bright, and the other way round: snow at night.
NIGHT = _under((28, 30, 52), (205, 210, 220))


def _photo(key: str, day: int, like: Picture, **more) -> Picture:
    return replace(
        like,
        asset_id=f"march-{key}",
        filename=f"march-{key}.jpg",
        taken_at=f"2025-03-{day:02}T11:00:00.000Z",
        scene=f"march-{key}",
        source_id=like.asset_id,
        is_favorite=False,
        story_key=None,
        drop_reason=None,
        **more,
    )


_LIKE = [p for p in LIBRARY if not p.is_video and p.width >= 960][::9]
_OTHERS = tuple(
    _photo(f"{day}", day, like)
    for day, like in zip((2, 4, 6, 8, 20, 22, 25, 28), _LIKE, strict=False)
)
_DRAWN = {"place": HOME, "width": _SIZE[0], "height": _SIZE[1], "size": _SIZE, "people": ()}
_TWO = (
    replace(_photo("arch", 12, _LIKE[0], **_DRAWN), is_favorite=True, thumbhash="CsgeKA=="),
    replace(_photo("evening", 16, _LIKE[1], **_DRAWN), is_favorite=True, thumbhash="yBQeKA=="),
)


# The HDR a film gets is the one most of its shots have: a photo with a gain map counts for PQ, a
# phone's video for HLG. So the HLG film has these beside the one arch.
_VIDEOS = tuple(
    replace(_photo(f"video-{day}", day, like), filename=f"march-video-{day}.mp4")
    for day, like in zip((3, 9, 21, 27), (p for p in LIBRARY if p.is_video), strict=False)
)


@contextmanager
def month_with_an_arch(
    asked: tuple, tmp_path_factory: pytest.TempPathFactory, fake_immich: FakeImmichServer
) -> Iterator[FakeImmichServer]:
    """The month, with this photo of an arch in it, for a film in this HDR or in none.

    The arch is an HDR photo then. Asked for with a next photo of its own, both are ordinary ones
    and the film has its HDR from the others."""
    drawn_arch, transfer, *own = asked
    following = own[0] if own else NEXT
    shape = own[1] if len(own) > 1 else _SIZE
    two = tuple(replace(photo, width=shape[0], height=shape[1], size=shape) for photo in _TWO)
    videos = _VIDEOS if transfer == HLG else ()
    root = tmp_path_factory.mktemp("arch")
    files = {}
    with library_with_held(root / "immich", fake_immich, (*_OTHERS, *two, *videos)) as server:
        for picture, drawn in zip(two, (drawn_arch, following), strict=True):
            files[picture.asset_id] = root / f"{picture.asset_id}.jpg"
            large = cv2.resize(drawn, shape, interpolation=cv2.INTER_AREA)
            for path in (files[picture.asset_id], server._thumbnail_paths[picture.asset_id]):
                cv2.imwrite(str(path), large, [cv2.IMWRITE_JPEG_QUALITY, 94])
        if transfer is not None and not own:
            _add_gain_map(files[_TWO[0].asset_id])
        # WHY ordinary: an HDR photo has other tones in a standard film, whatever the join does.
        if transfer == PQ and own:
            for picture in _OTHERS:
                files[picture.asset_id] = root / f"{picture.asset_id}.jpg"
                shutil.copyfile(picture.source, files[picture.asset_id])
                _add_gain_map(files[picture.asset_id])
        if videos:
            hlg_video(root / "hlg.mp4")
            files |= {picture.asset_id: root / "hlg.mp4" for picture in videos}
        with server.serving(files):
            yield server


def openings_of(film: FilmSlice) -> list:
    return [unit for unit in film.plan.units if unit.effect == OPENING]


def follow(film: FilmSlice) -> bool:
    """Whether the evening comes right after the arch: without that no film could go through it."""
    order = [row["asset_id"] for row in film.cut["carriers"]]
    return ("march-arch", "march-evening") in zip(order, order[1:], strict=False)


def small_frames(film: FilmSlice) -> np.ndarray:
    """The film, thirty frames a second."""
    wide, high = 180, 320
    command = ["ffmpeg", "-v", "error", "-i", str(film.film), "-vf"]
    command += [f"fps=30,scale={wide}:{high}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    pixels = subprocess.run(command, capture_output=True, check=True).stdout  # noqa: S603
    return np.frombuffer(pixels, np.uint8).reshape(-1, high, wide, 3).astype(int)


def is_colour(frame: np.ndarray, colour: tuple[int, int, int]) -> np.ndarray:
    return np.abs(frame - colour).max(-1) < 24


def through_it(film: FilmSlice) -> list[np.ndarray]:
    """The frames with the evening in the arch: the wall and the evening's sky both show."""
    return [
        frame
        for frame in small_frames(film)
        if is_colour(frame, WALL).mean() > 0.02 and is_colour(frame, _EVENING).mean() > 0.02
    ]


def horizon_of(frame: np.ndarray) -> float:
    """Where the evening's sky ends in the middle of a frame, as a share of its height."""
    rows = np.flatnonzero(is_colour(frame, _EVENING)[:, 80:100].mean(1) > 0.5)
    return (rows.max() + 1) / len(frame)


def assert_the_photos_keep_their_own_colours(
    tmp_path: Path, library: FakeImmichServer, transfer: str, outbound_trap: OutboundTrap
) -> None:
    """The arch is an HDR photo and the evening is not, so the join has one of each."""
    env = outbound_trap.env() | HEAVY_ONES | HDR_OUTPUT
    effects = ALLOWS_IT + MODEL + NO_OTHERS
    film, plain = (
        make_film(tmp_path / name, library, *ASKED, effects=effects + more, env=env)
        for name, more in (("film", ""), ("plain", NOBODY_LOOKS))
    )
    assert follow(plain) and len(openings_of(film)) == 1 and not openings_of(plain)
    assert_hdr(film.film, transfer)
    assert_hdr(plain.film, transfer)

    drawn, cut = frames_of(film.film), frames_of(plain.film)
    assert len(drawn) == len(cut)
    order = [row["asset_id"] for row in plain.cut["carriers"]].index("march-evening")
    story = story_of(plain.home, str(plain.cut["__run_id__"]))
    rate = len(cut) / plain.seconds
    # The story tells whole seconds, rounded down; the cut itself is the change in the plain film.
    starts, second, ends = (round(story[n].at * rate) for n in (order - 1, order, order + 1))
    changes = np.abs(np.diff(cut[second - 9 : second + 40], axis=0)).mean(axis=(1, 2, 3))
    at = (second - 8 + int(changes.argmax())) / rate
    # The rest of the film is the same one.
    apart = np.abs(drawn - cut).mean(axis=(1, 2, 3))
    assert max(apart[: starts - 9].max(), apart[ends + 40 :].max()) < 4

    def seen(frames: np.ndarray, aside: float) -> list[tuple[int, int, int]]:
        """The colours at the left edge and along the bottom, this many seconds from the cut."""
        frame = frames[round((at + aside) * rate)]
        return [colour_of(part) for part in (frame[:, :9].repeat(11, 1), frame[-12:].repeat(8, 0))]

    # Right before the join and right after it, both photos have the codes of the plain film.
    sides = {aside: (seen(drawn, aside), seen(cut, aside)) for aside in (-1.6, 1.2, 2.0)}
    for aside, (here, there) in sides.items():
        assert np.abs(np.subtract(here, there)).max() <= 3, (aside, sides)
    # And in the join, where both are on the screen.
    wall, sky = seen(cut, -1.6)[0], colour_of(cut[round((at + 1.2) * rate)][:30].repeat(4, 0))
    within = drawn[round((at - 1.5) * rate) : round((at + 1.1) * rate)]
    shares = [(share_of(frame, wall, 12), share_of(frame, sky, 12)) for frame in within]
    assert sum(min(both) > 0.02 for both in shares) >= 8, (wall, sky, shares)


def assert_the_view_changes_over_as_in_an_ordinary_film(
    tmp_path: Path, library: FakeImmichServer, transfer: str, outbound_trap: OutboundTrap
) -> None:
    """The start and the end of the join are right however its two pictures mix: the tones between
    them, in its middle, are what an HDR film gets wrong."""
    effects, env = (
        ALLOWS_IT + MODEL + NO_OTHERS,
        outbound_trap.env() | HEAVY_ONES,
    )
    hdr, ordinary = (
        make_film(tmp_path / name, library, *ASKED, effects=effects, env=env | output)
        for name, output in (("hdr", HDR_OUTPUT), ("ordinary", NO_HDR))
    )
    assert len(openings_of(hdr)) == 1 and openings_of(hdr) == openings_of(ordinary)
    assert_hdr(hdr.film, transfer)
    assert_standard(ordinary.film)

    order = [row["asset_id"] for row in ordinary.cut["carriers"]].index("march-evening")
    second = story_of(ordinary.home, str(ordinary.cut["__run_id__"]))[order].at
    seen, wanted = (
        lightness(frames_of(film.film, second - 1.6, 2.0)[:, 14:56, 36:60], mark)
        for film, mark in ((hdr, transfer), (ordinary, STANDARD))
    )
    assert len(seen) == len(wanted)
    # The bright sky through the arch turns into the night's: these frames have neither.
    sky = np.median(wanted[:, 6:16, 8:16], axis=(1, 2))
    between = np.flatnonzero((sky > 20) & (sky < 70))
    assert len(between) >= 5, sky.round()
    off = [np.percentile(np.abs(seen[at] - wanted[at]), 90) for at in between]
    assert max(off) < 3, np.round(off, 1)


def lightness(codes: np.ndarray, transfer: str) -> np.ndarray:
    """How light each pixel looks on a screen, from 0 to 100."""
    light = light_of(codes, transfer)
    return np.where(light > 0.0089, 116 * np.cbrt(light) - 16, 903.3 * light)
