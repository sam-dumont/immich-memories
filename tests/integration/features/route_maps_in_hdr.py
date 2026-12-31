"""The map of a recorded route in a finished HDR film: as bright as in a standard one, and the
photos beside it in the colours they have in the same film without it."""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from immich_memories.analysis.dynamic.cost import Level
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from immich_memories.titles.map_look import ON_PAPER
from tests.e2e.fake_immich import FakeImmichServer, _add_gain_map
from tests.e2e.fake_library import LIBRARY, Picture
from tests.features.cli_harness import OutboundTrap
from tests.integration.features.cuts import story_of
from tests.integration.features.film_slice import FilmSlice
from tests.integration.features.hdr_films import (
    HDR_OUTPUT,
    HLG,
    PQ,
    STANDARD,
    assert_hdr,
    assert_standard,
    flat_hlg_video,
    frame_at,
    frames_of,
)
from tests.integration.features.real_editor import SERVED
from tests.integration.features.recordings import journey_files, race_files
from tests.integration.features.route_films import (
    MONTH,
    ONLY_A_MAP,
    RACE,
    TRIP,
    RaceFilm,
    maps_of,
    race_films,
)
from tests.integration.features.trip_maps_in_hdr import (
    _GRAPHICS_WHITE,
    _SAME_MAP,
    _SAME_SHOT,
    _on_screen,
)

# The film's own size.
_WHOLE = 1280, 720
# How far apart the two may look (CIELAB): in a blue as dark as the line, a step of 255 is nothing.
_SAME_LINE = 3
# The two maps, and the machine each is chosen for.
_DRAWN_ON = {ROUTE_TILTED: Level.HEAVY, ROUTE_ABOVE: Level.MEDIUM}
# Some of the race's photos, from before the start to the medal: with ten the film has no time for
# a map.
_SOME = tuple(RACE[round(number * (len(RACE) - 1) / 13)] for number in range(14))
_CLIP = next(p for p in LIBRARY if p.is_video and p.width > p.height)


def _pictures(transfer: str, race: tuple[Picture, ...] = _SOME) -> tuple[Picture, ...]:
    """Photos of the race; for an HLG film most of them are videos, for the film takes the HDR of
    most of its shots."""
    if transfer == PQ:
        return race
    return tuple(
        picture
        if picture in {race[0], race[-1]}
        else replace(
            picture, kind="video", filename=f"RACE_{number:04}.mp4", source_id=_CLIP.asset_id,
            seconds=_CLIP.seconds, width=_CLIP.width, height=_CLIP.height,
        )
        for number, picture in enumerate(race)
    )  # fmt: skip


def _originals(root: Path, pictures: tuple[Picture, ...], transfer: str) -> dict[str, Path]:
    if transfer == HLG:
        grey = root / "grey.mp4"
        flat_hlg_video(grey, 500, 500)
        return {picture.asset_id: grey for picture in pictures if picture.is_video}
    files = {}
    for picture in pictures:
        if picture.is_video or not picture.source.is_file():
            continue
        files[picture.asset_id] = path = root / f"{picture.asset_id}.jpg"
        shutil.copy(picture.source, path)
        _add_gain_map(path)
    return files


def _beside(film: FilmSlice, transfer: str, keys: tuple[str, ...]) -> list[np.ndarray]:
    """The mean colour of these shots, each in the middle of its time.

    A photo drifts while it stands, and beside a map it stands for less time. The mean of its whole
    frame hardly moves with that: by 3 codes, where a wrong transfer moves it by 90."""
    assert_hdr(film.film, transfer)
    order = [row["asset_id"] for row in film.cut["carriers"]]
    shots = story_of(film.home, str(film.cut["__run_id__"]))
    middles = [shots[order.index(key)].middle for key in keys]
    return [frame_at(film.film, middle).reshape(-1, 3).mean(axis=0) for middle in middles]


def _middle_of_the_line(frame: np.ndarray) -> np.ndarray:
    """Where the line runs on a map, without its edges.

    They say nothing: a film keeps colour at half its size, so they take some of the rim's,
    and more of it in one kind of film than in another."""
    blue = (np.abs(frame - ON_PAPER.line).max(axis=2) < 60).astype(np.uint8)
    middle = cv2.erode(blue, np.ones((5, 5), np.uint8)) > 0
    assert middle.sum() > 200, "there is no way on this map"
    return middle


def _as_seen(colour: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(np.float32(colour)[None, None] / 255, cv2.COLOR_RGB2LAB)[0, 0]


def assert_a_route_map_is_as_bright_as_in_a_standard_film(
    tmp_path: Path,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
    transfer: str,
    effect: str,
) -> None:
    make = race_films(tmp_path, fake_immich, outbound_trap)
    pictures = _pictures(transfer)
    asked = {"again": False, "pictures": pictures, "effects": ONLY_A_MAP}
    asked |= {"originals": _originals(tmp_path, pictures, transfer), "level": _DRAWN_ON[effect]}
    bare, _, _ = make({}, name="bare", env=HDR_OUTPUT, **asked)

    made, _, _ = make(race_files(), name=f"{effect}-hdr", env=HDR_OUTPUT, **asked)
    standard, _, _ = make(race_files(), name=f"{effect}-standard", **asked)
    assert_hdr(made.film, transfer)
    assert_standard(standard.film)
    assert [unit.effect for film in (made, standard) for unit in maps_of(film)] == [effect] * 2
    _assert_as_bright(made, standard, transfer)

    _assert_the_shots_beside_it_are_as_without(made, bare, transfer)


def assert_the_maps_of_a_month_are_as_bright_as_in_a_standard_one(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap, transfer: str
) -> None:
    """A month with one outing that stood out, on the ground from outside."""
    # A day stands out of a month with all of its photos, not with ten.
    race = _pictures(transfer, tuple(RACE))
    make = race_films(tmp_path, fake_immich, outbound_trap)
    _assert_a_longer_film_as_bright(
        make, tmp_path, transfer, race_files(), race, about=MONTH, seconds=130
    )


def assert_the_maps_of_a_journey_are_as_bright_as_in_a_standard_one(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap, transfer: str
) -> None:
    """A journey recorded day by day, on plain paper."""
    make = race_films(tmp_path, fake_immich, outbound_trap)
    _assert_a_longer_film_as_bright(
        make, tmp_path, transfer, journey_files(), (), about=TRIP, seconds=100, tiles=False
    )


def _assert_a_longer_film_as_bright(
    make: RaceFilm, root: Path, transfer: str, files: dict[str, bytes], more: tuple[Picture, ...],
    **asked: object,
) -> None:  # fmt: skip
    originals = _originals(root, (*SERVED.values(), *more), transfer)
    asked |= {"again": False, "pictures": more, "effects": ONLY_A_MAP}
    asked |= {"originals": originals, "level": Level.HEAVY}
    bare, _, _ = make({}, name="bare", env=HDR_OUTPUT, **asked)
    made, _, _ = make(files, name="hdr", env=HDR_OUTPUT, **asked)
    standard, _, _ = make(files, name="standard", **asked)
    assert_hdr(made.film, transfer)
    assert_standard(standard.film)
    _assert_as_bright(made, standard, transfer)
    _assert_the_shots_beside_it_are_as_without(made, bare, transfer)


def _assert_the_shots_beside_it_are_as_without(
    made: FilmSlice, bare: FilmSlice, transfer: str
) -> None:
    there = {row["asset_id"] for row in bare.cut["carriers"]}
    keys = tuple(key for unit in maps_of(made) for key in unit.beside if key in there)
    assert keys
    here, alone = (_beside(film, transfer, keys) for film in (made, bare))
    print(transfer, "beside the maps", here, "without them", alone)
    assert np.abs(np.subtract(here, alone)).max() <= _SAME_SHOT


def _assert_as_bright(made: FilmSlice, standard: FilmSlice, transfer: str) -> None:
    assert maps_of(made)
    for ours, theirs in zip(maps_of(made), maps_of(standard), strict=True):
        _assert_one_as_bright(made, ours, standard, theirs, transfer)


def _assert_one_as_bright(
    made: FilmSlice, ours: Unit, standard: FilmSlice, theirs: Unit, transfer: str
) -> None:
    # The marker rides, then all of the route stands still with its figures.
    lines = []
    for left in (6.0, 1.8):
        second = made.starts_at(ours) + made.seconds_of(ours) - left
        there = standard.starts_at(theirs) + standard.seconds_of(theirs) - left
        hdr = _on_screen(made.film, second, transfer, _WHOLE)
        plain = _on_screen(standard.film, there, STANDARD, _WHOLE)
        apart = np.abs(np.median(hdr, axis=(0, 1)) - np.median(plain, axis=(0, 1))).max()
        middle = _middle_of_the_line(hdr)
        [codes] = frames_of(made.film, second, 0.2, size=_WHOLE)[:1]
        lines.append(np.median(codes[middle], axis=0))
        brightest = float(np.percentile(frame_at(made.film, second)[..., 0], 99.9))
        said = f"{transfer}, {ours.effect}, {left} s before its end: ground {apart}, line {lines[-1]}, {brightest}"
        print(said)
        assert apart <= _SAME_MAP, said
        assert brightest <= _GRAPHICS_WHITE[transfer] + _SAME_SHOT, said
    # Standing still it has the blue it was drawn in. Riding it has that too, but for what moving
    # costs the compression: in PQ it was 3.2 from the standard film's, and 0.3 in the same film
    # made without loss (`output.crf` 0), so the drawing itself is right.
    blue = np.median(hdr[middle], axis=0)
    assert np.linalg.norm(_as_seen(blue) - _as_seen(ON_PAPER.line)) <= _SAME_LINE, blue
    assert np.abs(np.subtract(*lines)).max() <= _SAME_SHOT, lines
