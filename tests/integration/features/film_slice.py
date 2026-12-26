"""One whole slice of a film with effects: `generate` on the fixture library, down to its pixels.

`make_film` runs the user's `generate` with production selection, preparation, planning and
render, and hands back the finished file with the plan it was drawn from. Two checks read that
file, and a step that drops a unit on the way, whichever it is, fails them:

- `FilmSlice.shows`: the unit's own drawing plays in the film, from one beat to another;
- `FilmSlice.pictures_at`: which pictures can be recognised in the film at a beat of the unit.
  It doesn't ask the drawing, so a drawing that shows nothing doesn't pass for its pictures.

`starts_at` and `enters_at` are the film's seconds a unit starts and its pictures come in at, to
compare with a song's beats; `click_track` makes a song whose beats are known.

`slice_library` serves each still's original as one flat colour of its own (`COLOURS`). Its
preview stays the photograph, so selection sees the library as it is. A crop, a tilt or a small
tile keeps its colour.

The effects are the ones this version ships, unless `effects` gives the child some of its own: a
script that sets `step._MAKERS` and `generate_dynamic._DRAWERS`. `FilmSlice.again` renders the
saved film once more. A join has no drawing: `FilmSlice.around_cut` gives the frames it is in,
and its own test says what they should show. The model producers are the scripted ones of
`scripted_preparation.py`; nothing else is replaced.
"""

from __future__ import annotations

import json
import subprocess
import wave
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from itertools import product
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.analysis.dynamic.units import DynamicPlan, Unit
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import Picture
from tests.features.cli_harness import RUN_ID, CliResult, UserHome, films_under
from tests.integration.features.real_editor import (
    HELD_PICTURES,
    SERVED,
    home_on,
    library_with_held,
    plan_of,
    run,
)
from tests.integration.features.scripted_preparation import _SCRIPTED_PREPARATION

# WHY: a drawing is scratch the run clears. The film can only be compared with it if a copy
# stays; what each drawer returns goes on to the film untouched.
_KEEP_DRAWINGS = """
import json as _json
import os as _os
import shutil as _shutil
from pathlib import Path as _Path

from immich_memories import generate_dynamic as _generate_dynamic


def _kept(drawer):
    def draw(asked, clips, studio):
        drawn = drawer(asked, clips, studio)
        folder = _Path(_os.environ["FEATURE_DRAWINGS"])
        folder.mkdir(parents=True, exist_ok=True)
        # Drawn again for the song's beat, a unit replaces its first drawing here as in the film.
        copy = folder / f"{asked.unit.key}{_Path(drawn.path).suffix}"
        _shutil.copyfile(drawn.path, copy)
        row = {"file": copy.name, "seconds": drawn.duration, "beats": asked.unit.beats}
        row["enters"] = asked.enters
        (folder / f"{asked.unit.key}.json").write_text(_json.dumps(row))
        return drawn

    return draw


_generate_dynamic._DRAWERS = {
    effect: _kept(drawer) for effect, drawer in _generate_dynamic._DRAWERS.items()
}
"""

# Frames are compared small: enough to tell two pictures apart, and an encoder changes little of
# it. The film has frames of its own rate, so a moment may be read one frame early or late.
_FPS = 25
_SIZE = (32, 18)
# A frame is the drawing's own when this share of it is no further off, out of 255, in any
# channel. The rest is room for a caption.
_ALIKE, _MOST = 24.0, 80
# A join takes this much of a unit at most, at each end.
_JOIN = 1.0
# How far a colour may drift in each channel, and the share of a frame a picture has to cover.
_SAME_COLOUR = 45
_SEEN = 0.03

# Colours that stay apart once encoded. Pictures that share one are far from each other in time.
_PALETTE = [c for c in product((20, 128, 236), repeat=3) if len(set(c)) > 1]
_STILLS = sorted((p for p in SERVED.values() if not p.is_video), key=lambda p: p.taken_at)
COLOURS: dict[str, tuple[int, int, int]] = {}


def _give_colours(stills: Sequence[Picture]) -> None:
    for number, picture in enumerate(stills):
        COLOURS[picture.asset_id] = _PALETTE[number * 7 % len(_PALETTE)]


_give_colours(_STILLS)


@contextmanager
def slice_library(
    root: Path, library: FakeImmichServer, more: tuple[Picture, ...] = ()
) -> Iterator[FakeImmichServer]:
    """A fake Immich of the test's own, whose stills are downloaded as their `COLOURS`.

    `more` are stills only this test's library has, one after the other in time.
    """
    _give_colours(more)
    folder = root / "colours"
    folder.mkdir(parents=True)
    originals = {}
    for picture in (*_STILLS, *more):
        originals[picture.asset_id] = folder / f"{picture.asset_id}.jpg"
        size = (900, 1200) if picture.height > picture.width else (1200, 900)
        Image.new("RGB", size, COLOURS[picture.asset_id]).save(originals[picture.asset_id])
    held = (*HELD_PICTURES, *more)
    with library_with_held(root / "immich", library, held) as server, server.serving(originals):
        yield server


@dataclass(frozen=True, slots=True)
class FilmSlice:
    """A finished film: its file, the cut it was made of, and the units planned over it."""

    home: UserHome
    result: CliResult
    film: Path
    # What selection wrote (`plan.private.json`), and the units planned over it.
    cut: dict[str, Any]
    plan: DynamicPlan
    drawings: Path
    effects: str
    sound: tuple[str, ...]

    def shows(
        self, unit: Unit, from_beat: float | None = None, to_beat: float | None = None
    ) -> bool:
        """Whether the finished film plays a unit of `plan` from one beat of it to another.

        Without beats, all of it but the second at each end that a join may fade.
        """
        return self._starts(unit, from_beat, to_beat) is not None

    def pictures_at(self, unit: Unit, beat: float) -> set[str]:
        """The pictures of the unit that can be recognised in the finished film at this beat of
        it; none when the film doesn't play it."""
        starts = self._starts(unit)
        if starts is None:
            return set()
        at = starts + beat * self._drawing(unit)["beat"]
        frame = _frames(self.film)[round(at * _FPS)]
        stills = [row.asset_id for row in unit.pictures if row.asset_id in COLOURS]
        return {asset_id for asset_id in stills if colour_share(frame, asset_id) >= _SEEN}

    def starts_at(self, unit: Unit) -> float:
        """The second of the film a unit starts at, to a frame or two.

        It is read from what moves in the unit's drawing; one that stands still can't tell.
        """
        starts = self._starts(unit)
        assert starts is not None, f"the film doesn't play {unit.key}"
        return starts

    def enters_at(self, unit: Unit) -> list[float]:
        """The seconds of the film the unit's pictures come in at, for those that have a moment."""
        starts = self.starts_at(unit)
        return [starts + at for at in self._drawing(unit)["enters"] if at is not None]

    def seconds_of(self, unit: Unit) -> float:
        """How long a unit's drawing plays."""
        drawing = self._drawing(unit)
        assert drawing is not None, f"{unit.key} was never drawn"
        return float(drawing["seconds"])

    def around_cut(self, before: str, after: str, seconds: float = 1.0) -> np.ndarray:
        """The film's frames (`_FPS` a second, small, in colour) around the change from one of
        its stills to the next: that long on both sides of where the second one takes over."""
        assert COLOURS[before] != COLOURS[after], "these two can't be told apart"
        frames, around = _frames(self.film), round(seconds * _FPS)
        first = np.array([colour_share(frame, before) for frame in frames])
        second = np.array([colour_share(frame, after) for frame in frames])
        for at in np.flatnonzero((second > first) & (second > _SEEN)):
            if first[max(0, at - around) : at].max(initial=0) > 0.3 and at + around <= len(frames):
                return frames[max(0, at - around) : at + around]
        raise AssertionError(f"the film doesn't go from {before} to {after}")

    def _drawing(self, unit: Unit) -> dict[str, Any] | None:
        """What the render last drew of a unit, with the seconds of one of its beats."""
        record = self.drawings / f"{unit.key}.json"
        if not record.is_file():
            return None
        drawing = json.loads(record.read_text())
        return drawing | {"beat": drawing["seconds"] / (drawing["beats"] or unit.beats)}

    def _starts(
        self, unit: Unit, from_beat: float | None = None, to_beat: float | None = None
    ) -> float | None:
        """The second of the film a unit starts at; None when these beats of it don't play."""
        drawing = self._drawing(unit)
        if drawing is None:
            return None
        seconds, beat = drawing["seconds"], drawing["beat"]
        join = min(_JOIN, seconds / 3)
        begins = join if from_beat is None else from_beat * beat
        ends = seconds - join if to_beat is None else to_beat * beat
        first, last = round(begins * _FPS), round(ends * _FPS)
        wanted = _frames(self.drawings / drawing["file"])[first:last]
        assert len(wanted), f"no frame of {unit.key} from beat {from_beat} to {to_beat}"
        film = _frames(self.film)
        apart = np.stack([_apart(film, frame) for frame in wanted])
        # Each frame of the drawing may be the film's own, the one before it or the one after.
        near = np.pad(apart, ((0, 0), (1, 1)), constant_values=np.inf)
        near = np.minimum(np.minimum(near[:, :-2], near[:, 2:]), near[:, 1:-1])
        rows = np.arange(len(wanted))
        places = range(len(film) - len(wanted) + 1)
        plays = [at for at in places if near[rows, at + rows].max() < _ALIKE]
        if not plays:
            return None
        return (min(plays, key=lambda at: apart[rows, at + rows].sum()) - first) / _FPS

    def again(self) -> FilmSlice:
        """The saved film rendered once more, as its owner does with `runs render`."""
        run_id = str(self.cut["__run_id__"])
        folder = self.drawings.with_name("drawings-again")
        result, film = _film(
            self.home, ("runs", "render", run_id, *self.sound), self.effects, folder
        )
        return replace(self, result=result, film=film, drawings=folder)


def make_film(
    root: Path,
    server: FakeImmichServer,
    *args: str,
    effects: str = "",
    music: Path | None = None,
    env: dict[str, str] | None = None,
    prepare: Callable[[UserHome], None] | None = None,
) -> FilmSlice:
    """`generate <args>` on this server's library, in a home of its own under `root`, with this
    song under it or none. `prepare` puts into that home what the film needs first."""
    sound = ("--no-music",) if music is None else ("--music", str(music))
    home = home_on(root / "home", server, env or {})
    if prepare is not None:
        prepare(home)
    folder = root / "drawings"
    result, film = _film(home, ("generate", *args, *sound, "--quiet"), effects, folder)
    found = RUN_ID.search(film.parent.name)
    assert found, film
    cut = plan_of(home, found.group(0)) | {"__run_id__": found.group(0)}
    plan = read_dynamic_plan(Path(cut["__attempt_dir__"]))
    assert plan is not None, result.explain()
    return FilmSlice(home, result, film, cut, plan, folder, effects, sound)


def _film(
    home: UserHome, args: tuple[str, ...], effects: str, drawings: Path
) -> tuple[CliResult, Path]:
    """Run the CLI with these effects, and the one film it added."""
    before = set(films_under(home.videos)) if home.videos.exists() else set()
    child = effects + _KEEP_DRAWINGS + _SCRIPTED_PREPARATION
    result = run(home, *args, child=child, env={"FEATURE_DRAWINGS": str(drawings)})
    assert result.returncode == 0, result.explain()
    [film] = [film for film in films_under(home.videos) if film not in before]
    return result, film


def click_track(path: Path, bpm: float, first: float = 0.4, seconds: float = 90.0) -> list[float]:
    """Write a song of nothing but clicks at this tempo, and return the seconds they are at."""
    rate = 48_000
    clicks = [float(at) for at in np.arange(first, seconds - 0.1, 60.0 / bpm)]
    noise = np.random.default_rng(7)
    sound = 0.02 * noise.standard_normal(int(seconds * rate))
    for at in clicks:
        start = int(at * rate)
        sound[start : start + 480] += 0.9 * np.hanning(480) * np.sign(noise.standard_normal(480))
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
    return clicks


def _apart(film: np.ndarray, frame: np.ndarray) -> np.ndarray:
    """How far each frame of a film is from this one, in its worst channel, captions aside."""
    return np.percentile(np.abs(film - frame).max(axis=-1), _MOST, axis=(1, 2))


def colour_share(frame: np.ndarray, asset_id: str) -> float:
    """How much of a frame has this picture's colour."""
    apart = np.abs(frame - np.array(COLOURS[asset_id], np.float32))
    return float((apart.max(axis=-1) < _SAME_COLOUR).mean())


def _frames(path: Path) -> np.ndarray:
    """A film's frames, small and in colour, `_FPS` a second."""
    width, height = _SIZE
    raw = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"fps={_FPS},scale={width}:{height}"]
        + ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3).astype(np.float32)
