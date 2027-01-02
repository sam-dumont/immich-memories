"""Films with outings somebody recorded, and what their route maps look like on the finished frames."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from immich_memories.analysis.dynamic.units import PASSAGE, Unit
from immich_memories.titles.map_look import ON_PAPER
from immich_memories.tracks.routes import ROUTES_FILE
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import household_people
from tests.features.cli_harness import OutboundTrap, UserHome
from tests.integration.features.film_slice import (
    FilmSlice,
    click_track,
    colour_share,
    make_film,
    slice_library,
)
from tests.integration.features.recordings import (
    CAPTIONED,
    GROUND_FROM_HERE,
    RACE_DAY,
    RACE_METRES,
    lay,
    race_pictures,
)

__all__ = [
    "AT_EITHER_END",
    "MOVES",
    "MONTH",
    "ONLY_A_MAP",
    "RACE",
    "TRIP",
    "RaceFilm",
    "assert_a_whole_map",
    "draws_what_it_says",
    "line_on",
    "frame_of",
    "letters_on",
    "maps_of",
    "race_films",
    "recorded_by_the_owner",
    "shots_of",
]

RACE = race_pictures()
# With pictures only near the start and at the finish, the whole map plays in one go.
AT_EITHER_END = RACE[:5] + RACE[-2:]
_DAY = ("--memory-type", "special_day", "--day", RACE_DAY, "--include-photos")
_IN_2025 = ("--year", "2025", "--include-photos")
MONTH = ("--memory-type", "monthly_highlights", "--month", "7", *_IN_2025)
TRIP = ("--memory-type", "trip", "--trip-index", "1", *_IN_2025)
# How much two frames a second apart differ at least while the map moves, of 255.
MOVES = 0.4
# The map is its one effect. Another costs a busy machine minutes, and has films of its own.
ONLY_A_MAP = """
from immich_memories.analysis.dynamic import step
step._MAKERS = ()
"""
RaceFilm = Callable[..., tuple[FilmSlice, list[float], FilmSlice | None]]


def recorded_by_the_owner(
    files: dict[str, bytes], *, scan: bool = False
) -> Callable[[UserHome], None]:
    """Puts these files into a home that knows whose they are."""

    def prepare(home: UserHome) -> None:
        people = home.root / "household.yaml"
        people.write_text(yaml.safe_dump(household_people(lambda n: f"person-{n.lower()}")))
        assert home.run("people", "import", "--from", str(people)).returncode == 0
        lay(home, files)
        if scan and files:
            # The journey needs every day. A film only waits ten seconds for new files.
            found = home.run("tracks", "scan")
            assert found.returncode == 0, found.explain()

    return prepare


def race_films(
    tmp_path: Path, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap
) -> RaceFilm:
    """The race's film with these files in the owner's folder, twice, and its song's beats.

    `ground` False leaves the public hosts to the trap, which refuses them. `originals` are files
    to serve for some of its pictures. `level` is what its effects may cost,
    `effects` more of the script it runs in. A length of `seconds` is the app's choice unless
    `strict` says the owner asked for it. `about` selects a film other than the race day."""

    def film(files, *asked, name="film", again=True, env=None, pictures=RACE, ground=True,
             music=True, tiles=True, titles=True, originals=None, level=None, effects="", seconds=None,
             strict=False, about=_DAY, scan=False):  # fmt: skip
        root = tmp_path / name
        root.mkdir()
        song = root / "click.wav" if music else None
        beats = click_track(song, 100, seconds=240.0) if song else []
        length = () if seconds is None else ("--duration", str(seconds))
        allowed = {"IMMICH_MEMORIES_NETWORK__MAP_TILES": "true"} if tiles else {}
        if not titles:
            allowed["IMMICH_MEMORIES_TITLE_SCREENS__ENABLED"] = "false"
        if level is not None:
            allowed["IMMICH_MEMORIES_EFFECTS__LEVEL"] = level.name.lower()
        with (
            slice_library(root, fake_immich, more=pictures) as server,
            server.serving(originals or {}),
        ):
            made = make_film(
                root, server, *about, *length, *asked, music=song,
                effects=CAPTIONED + (GROUND_FROM_HERE if ground else "") + effects,
                env=outbound_trap.env() | allowed | (env or {}),
                prepare=recorded_by_the_owner(files, scan=scan),
                strict=strict,
            )  # fmt: skip
            return made, beats, made.again() if again else None

    return film


def maps_of(film: FilmSlice) -> list[Unit]:
    return [unit for unit in film.plan.units if unit.kind == PASSAGE]


def shots_of(film: FilmSlice) -> list[str]:
    return [row["asset_id"] for row in film.cut["carriers"]]


def frame_of(film: FilmSlice, at: float) -> np.ndarray:
    raw = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-ss", f"{at:.3f}", "-i", str(film.film), "-frames:v", "1"]
        + ["-vf", "scale=1280:720", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(720, 1280, 3).astype(int)


def _inked(frame: np.ndarray) -> np.ndarray:
    ink = [np.abs(frame - colour).max(axis=2) < 40 for colour in (ON_PAPER.line, ON_PAPER.letters)]
    return np.logical_or(*ink).astype(np.uint8)


def letters_on(film: FilmSlice, at: float) -> int:
    """How many pieces of ink the size of a letter are on the map: the way is far larger."""
    _, _, stats, _ = cv2.connectedComponentsWithStats(_inked(frame_of(film, at)), connectivity=8)
    return int(np.isin(stats[1:, cv2.CC_STAT_AREA], range(12, 700)).sum())


def line_on(film: FilmSlice, at: float) -> np.ndarray:
    """Where the route's line is on the film's own frame at a second of it: x and y, in pixels."""
    frame = frame_of(film, at)
    inked = (np.abs(frame - ON_PAPER.line).max(axis=2) < 40).astype(np.uint8)
    _, piece, stats, _ = cv2.connectedComponentsWithStats(inked, connectivity=8)
    # The pin of a place beside the way is no part of the line.
    parts = [n for n, row in enumerate(stats) if n and row[cv2.CC_STAT_AREA] > 0.1 * inked.sum()]
    down, across = np.nonzero(np.isin(piece, parts))
    return np.stack([across, down], axis=1).astype(float)


def _degrees_of_the_course(line: np.ndarray) -> float:
    """How far round the line goes. The recording runs on a circle, and so does its line seen from
    above: some radius and middle have every pixel of it within a line's width."""
    x, y = (line - line.mean(axis=0)).T
    fitted = np.linalg.lstsq(np.stack([x, y, np.ones_like(x)], 1), x * x + y * y, rcond=None)[0]
    middle = fitted[:2] / 2
    radius = np.sqrt(fitted[2] + middle @ middle)
    off = np.abs(np.hypot(x - middle[0], y - middle[1]) - radius)
    assert np.percentile(off, 95) < 6 and radius < 2000
    at = np.sort(np.degrees(np.arctan2(y - middle[1], x - middle[0])))
    return 360 - float(np.diff(at, append=at[0] + 360).max())


def draws_what_it_says(film: FilmSlice, at: float, degrees: float) -> None:
    """The line on the map is as long as the distance beside it, which is the day's."""
    [saved] = {path.read_text() for path in film.home.root.rglob(ROUTES_FILE)}
    [day] = json.loads(saved)["days"]
    drawn = RACE_METRES * _degrees_of_the_course(line_on(film, at)) / degrees
    assert drawn == pytest.approx(day["metres"], rel=0.03)


def _fills_screen(film: FilmSlice, at: float, key: str) -> bool:
    """A map can stand next to two photos sharing a screen. Both must be visible and
    together cover as much of the frame as a photo on its own."""
    row = next(row for row in film.cut["carriers"] if row["asset_id"] == key)
    frame = film.frame_at(at)
    shares = [colour_share(frame, picture) for picture in row["slot"] or [key]]
    return min(shares) > 0.3 and sum(shares) > 0.8


def _ends(film: FilmSlice, unit: Unit) -> float:
    """The second a map gives way to the photo after it, which then has the frame.

    `starts_at` compares frames too small to hold a thin line: on plain paper, with nothing else to
    go by, it can be a second out."""
    about = film.starts_at(unit) + film.seconds_of(unit)
    near = [about + n / 25 for n in range(-38, 39)]
    filled = [at for at in near if _fills_screen(film, at, unit.beside[1])]
    assert filled, f"the photo after the map of {unit.options['day']} isn't there at {about:.1f} s"
    return filled[0]


def assert_a_whole_map(film: FilmSlice, unit: Unit) -> None:
    """A map of a whole way on the film's frames: the photo before leaves into it, the marker
    rides, all of the way stands still with its figures, and the next photo opens out of it."""
    before, after = unit.beside
    ends = _ends(film, unit)
    starts = ends - film.seconds_of(unit)
    order = shots_of(film)
    assert order.index(after) == order.index(before) + 1
    assert _fills_screen(film, starts - 0.2, before)
    assert colour_share(film.frame_at(starts + 3), before) < 0.05
    # On a map in pieces, the marker takes longer to pick up speed on the last stretch.
    sample = (3.4, 4.4) if unit.options.get("piece") else (2.4, 3.4)
    riding = [frame_of(film, starts + at) for at in sample]
    assert np.abs(riding[0] - riding[1]).mean() > MOVES
    standing = [frame_of(film, at) for at in (ends - 2.6, ends - 1.8)]
    assert np.abs(standing[0] - standing[1]).mean() < MOVES / 2
    assert len(line_on(film, ends - 1.8)) > 200
    assert letters_on(film, ends - 1.8) >= 3
    assert _fills_screen(film, ends + 0.1, after)
