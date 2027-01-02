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
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import product
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from PIL import Image

from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.analysis.dynamic.units import SHOT, DynamicPlan, Unit
from tests.e2e.fake_immich import EDITED, FakeImmichServer
from tests.e2e.fake_library import HELD_PICTURES, Picture
from tests.features.cli_harness import RUN_ID, CliResult, UserHome, films_under
from tests.integration.features.real_editor import (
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
# To find a unit in its film, all frames of both: read at less than their own rate, each leaves out
# others, and in a fast move one frame is far from the next.
_EVERY = 30
_SIZE = (32, 18)
# A frame is the drawing's own when this share of it is no further off, out of 255, in any
# channel. The rest is room for a caption.
_ALIKE, _MOST = 24.0, 80
# A join takes this much of a unit at most, at each end.
_JOIN = 1.0
# How far a colour may drift in each channel, and the share of a frame a picture has to cover.
_SAME_COLOUR = 45
_SEEN = 0.03
# A small picture coming in dims the one behind it to this. A full 236 is then 47 lower, which is
# past the drift; no other colour of the palette comes that near.
_DIMMED = 0.8

# Colours that stay apart once encoded. Pictures that share one are far from each other in time.
_PALETTE = [c for c in product((20, 128, 236), repeat=3) if len(set(c)) > 1]
_STILLS = sorted((p for p in SERVED.values() if not p.is_video), key=lambda p: p.taken_at)


def _colour_of(number: int) -> tuple[int, ...]:
    return _PALETTE[number * 7 % len(_PALETTE)]


COLOURS = {p.asset_id: _colour_of(n) for n, p in enumerate(_STILLS)}
# The side of a marked still's square, of the 900 its short side has.
_MARK = 260
# Grey is the one kind of colour the palette leaves out, so no other still is mistaken for a mark.
_MARK_COLOUR = (128, 128, 128)


def _mark_corner(picture: Picture, size: tuple[int, int], subject: bool) -> tuple[int, int]:
    # A portrait cropped around a face can lose its middle. Keep the whole mark on the
    # source even when the face touches an edge.
    x = y = 0.5
    if subject and picture.faces:
        face = max(picture.faces, key=lambda face: face.w * face.h)
        x, y = face.x + face.w / 2, face.y + face.h / 2
    left = min(size[0] - _MARK, max(0, round(size[0] * x - _MARK / 2)))
    top = min(size[1] - _MARK, max(0, round(size[1] * y - _MARK / 2)))
    return left, top


@contextmanager
def slice_library(
    root: Path,
    library: FakeImmichServer,
    *,
    marked: bool = False,
    mark_subject: bool = False,
    times: int = 1,
    more: Sequence[Picture] = (),
    clip: Path | None = None,
) -> Iterator[FakeImmichServer]:
    """A fake Immich of the test's own, whose stills are downloaded as their `COLOURS`.

    `more` are stills only this library has. A copy of another still has the colour of that one.

    `marked` puts a square of another colour in the middle of each (`mark_share`): on one flat
    colour, nobody sees a zoom. Use `mark_subject` to mark the largest face instead.
    With `clip` every still is a Live Photo that has this one. `times` makes them larger, enough pixels to be cropped."""
    folder = root / "colours"
    folder.mkdir(parents=True)
    originals = {}
    for number, still in enumerate(more):
        COLOURS[still.asset_id] = COLOURS.get(still.source_id) or _colour_of(number)
    for picture in (*_STILLS, *more):
        originals[picture.asset_id] = folder / f"{picture.asset_id}.jpg"
        size = (900, 1200) if picture.height > picture.width else (1200, 900)
        still = Image.new("RGB", size, COLOURS[picture.asset_id])
        if marked or mark_subject:
            left, top = _mark_corner(picture, size, mark_subject)
            still.paste(_MARK_COLOUR, (left, top, left + _MARK, top + _MARK))
        still = still.resize((size[0] * times, size[1] * times), Image.Resampling.NEAREST)
        still.save(originals[picture.asset_id])
        if picture.edited:
            # The film asks for Immich's edit, a horizontal mirror in this library.
            edited = folder / f"{picture.asset_id}.edited.jpg"
            still.transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(edited)
            originals[picture.asset_id + EDITED] = edited
    held = (*HELD_PICTURES, *more)
    # The library's own Live Photos keep their clips.
    stills = (p.asset_id for p in _STILLS if clip and not p.live_video_id)
    plays = dict.fromkeys(stills, clip) if clip else {}
    with (
        library_with_held(root / "immich", library, held, plays) as server,
        server.serving(originals),
    ):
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

    def begins(self, asset_id: str) -> float:
        """The second of the film a shot begins at, as the run's own record has it."""
        record = json.loads((self.film.parent / "run_metadata.json").read_text())
        return float(record["shot_times"][asset_id][0])

    def lasts(self, asset_id: str) -> float:
        """How many seconds of the film a shot has, from the same record."""
        record = json.loads((self.film.parent / "run_metadata.json").read_text())
        return float(record["shot_times"][asset_id][1])

    def drawn(self, unit: Unit) -> bool:
        """Whether the render drew a unit at all."""
        return self._drawing(unit) is not None

    def seconds_of(self, unit: Unit) -> float:
        """How long the render last drew a unit."""
        drawing = self._drawing(unit)
        assert drawing is not None, f"{unit.key} was never drawn"
        return float(drawing["seconds"])

    def frame_at(self, seconds: float) -> np.ndarray:
        """The finished film's frame at this second, small and in colour."""
        return _frames(self.film)[round(seconds * _FPS)]

    @property
    def seconds(self) -> float:
        """How long the finished film is."""
        return len(_frames(self.film)) / _FPS

    def around_cut(
        self, before: str, after: str, seconds: float = 1.0, *, later_than: float = 0.0
    ) -> np.ndarray:
        """The film's frames (`_FPS` a second, small, in colour) around the change from one of
        its stills to the next: that long on both sides of where the second one takes over.

        Colours repeat in a long film: `later_than` skips what comes before that second."""
        around, at = round(seconds * _FPS), self._change(before, after, later_than)
        return _frames(self.film)[max(0, at - around) : at + around]

    def changes_at(self, before: str, after: str, *, later_than: float = 0.0) -> float:
        """The second of the film where the second of two stills takes over from the first."""
        return self._change(before, after, later_than) / _FPS

    def _change(self, before: str, after: str, later_than: float) -> int:
        assert COLOURS[before] != COLOURS[after], "these two can't be told apart"
        frames = _frames(self.film)
        first = np.array([colour_share(frame, before) for frame in frames])
        second = np.array([colour_share(frame, after) for frame in frames])
        for at in np.flatnonzero((second > first) & (second > _SEEN)):
            if (
                at > later_than * _FPS
                and first[max(0, at - _FPS) : at].max(initial=0) > 0.3
                and at + _FPS <= len(frames)
            ):
                return int(at)
        raise AssertionError(f"the film doesn't go from {before} to {after}")

    def _drawing(self, unit: Unit) -> dict[str, Any] | None:
        """What the render last drew of a unit, with the seconds of one of its beats."""
        record = self.drawings / f"{unit.key}.json"
        if not record.is_file():
            return None
        drawing = json.loads(record.read_text())
        # An effect on one shot has a length and no beats: all of it counts as one.
        return drawing | {"beat": drawing["seconds"] / (drawing["beats"] or unit.beats or 1)}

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
        first, last = round(begins * _EVERY), round(ends * _EVERY)
        clip = self.drawings / drawing["file"]
        wanted = _frames(clip, _EVERY)[first:last]
        assert len(wanted), f"no frame of {unit.key} from beat {from_beat} to {to_beat}"
        # A ramp is drawn at the clip's own size. Compare it with the part of the
        # film it fills, leaving out the side bars of an upright video.
        aspect = _aspect(clip) if unit.kind == SHOT else None
        at = _place_of(wanted, _frames(self.film, _EVERY, aspect))
        return None if at is None else (at - first) / _EVERY

    def again(self) -> FilmSlice:
        """The saved film rendered once more, as its owner does with `runs render`."""
        run_id = str(self.cut["__run_id__"])
        folder = self.drawings.with_name("drawings-again")
        result, film = _film(
            self.home, ("runs", "render", run_id, *self.sound), self.effects, folder
        )
        return replace(self, result=result, film=film, drawings=folder)


def with_ready(*parts: str) -> str:
    """The child's code for a film that uses what no film does yet (`analysis.dynamic.unready`)."""
    # WHY: what finds and draws these is kept working for the day they are ready.
    return f"""
from immich_memories.analysis.dynamic import unready

unready.NOT_READY -= {set(parts)!r}
"""


# WHY: how much of the library fits is the app's to say, and a film of a year of this one would be
# long. So a test says how long its film is, as if the app had: one whose effects may make it longer.
LENGTH_IS_THE_APPS = """
import importlib as _importlib

from immich_memories.planning.auto_duration import DURATION_FROM_MATERIAL as _BY_THE_APP

_generate = _importlib.import_module("immich_memories.cli.generate")
_generate.duration_source_of = lambda **_asked: _BY_THE_APP
"""


def make_film(
    root: Path,
    server: FakeImmichServer,
    *args: str,
    effects: str = "",
    music: Path | None = None,
    env: dict[str, str] | None = None,
    prepare: Callable[[UserHome], None] | None = None,
    strict: bool = False,
) -> FilmSlice:
    """`generate <args>` with effects on and this server's library, in a home of its own under
    `root`, with this song under it or none. `prepare` puts into that home what the film needs
    first. A `--duration` among `args` is one the app might have chosen, unless it is `strict`:
    then somebody asked for it."""
    if not strict:
        effects = LENGTH_IS_THE_APPS + effects
    sound = ("--no-music",) if music is None else ("--music", str(music))
    home = home_on(root / "home", server, env or {})
    # In the config file, so a test can still turn them off there or in the environment.
    config = yaml.safe_load(home.config_path.read_text())
    home.write_config(config | {"effects": {"level": "auto"}})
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


def _place_of(wanted: np.ndarray, film: np.ndarray) -> int | None:
    """The frame of a film these frames start at; None when it doesn't play them all.

    A place that is wrong for one of them is not compared any further.
    """
    places = np.arange(len(film) - len(wanted) + 1)
    off = np.zeros(len(places))
    for row, frame in enumerate(wanted):
        if not len(places):
            return None
        # A frame may be the film's own, the one before it or the one after.
        around = places[:, None] + row + np.array([-1, 0, 1])
        inside = (around >= 0) & (around < len(film))
        asked = np.unique(around[inside])
        apart = np.full(len(film), np.inf)
        apart[asked] = _apart(film[asked], frame)
        near = np.where(inside, apart[around.clip(0, len(film) - 1)], np.inf).min(axis=1)
        # A thin route line can fit entirely inside the allowance for captions.
        # Rank the frames that pass that check by the whole drawing.
        off += np.abs(film[places + row] - frame).mean(axis=(1, 2, 3))
        places, off = places[near < _ALIKE], off[near < _ALIKE]
    return int(places[np.argmin(off)]) if len(places) else None


def _apart(film: np.ndarray, frame: np.ndarray) -> np.ndarray:
    """How far each frame of a film is from this one, in its worst channel, captions aside."""
    return np.percentile(np.abs(film - frame).max(axis=-1), _MOST, axis=(1, 2))


def stretches_apart(film: Path, other: Path, by: float) -> list[tuple[float, float]]:
    """From which second to which the frames of two films of one length are more than `by` levels
    apart on average, out of 255. Another picture is 20 and more; the same one a little further
    on in its move is less, and encoding it twice makes about 1."""
    shown, wanted = _frames(film), _frames(other)
    assert shown.shape == wanted.shape, (len(shown) / _FPS, len(wanted) / _FPS)
    apart = np.abs(shown - wanted).max(axis=-1).mean(axis=(1, 2))
    places = np.flatnonzero(apart > by)
    # A second alike between two of them makes them two.
    stretches = np.split(places, np.flatnonzero(np.diff(places) > _FPS) + 1)
    return [(row[0] / _FPS, row[-1] / _FPS) for row in stretches if len(row)]


def colour_share(frame: np.ndarray, asset_id: str) -> float:
    """How much of a frame has this picture's colour, in full light or behind another picture.

    A colour counts as the one it is nearest to: the lifted blur behind a photo comes within
    reach of another colour that is dimmed.
    """
    return float(_colour_shares(frame)[_PALETTE.index(COLOURS[asset_id])])


def _colour_shares(frame: np.ndarray) -> np.ndarray:
    """How much of a frame has each colour of the palette."""
    colours = np.array(_PALETTE, np.float32)
    lights = np.concatenate([colours, colours * _DIMMED])
    apart = np.abs(frame[..., None, :] - lights).max(axis=-1)
    nearest = (apart.argmin(axis=-1) % len(_PALETTE))[apart.min(axis=-1) < _SAME_COLOUR]
    return np.bincount(nearest, minlength=len(_PALETTE)) / apart[..., 0].size


def mark_share(frame: np.ndarray) -> float:
    """How much of a frame has the colour of the stills' marks."""
    apart = np.abs(frame - np.array(_MARK_COLOUR, np.float32))
    return float((apart.max(axis=-1) < _SAME_COLOUR).mean())


def marks_shown(film: Path, asset_ids: Iterable[str]) -> list[list[float]]:
    """How much of the screen each still's mark takes, in every frame the still is on alone.

    Nothing for a still that is on for under half a second: a title or an ending fading through
    white passes the colours of other stills on its way."""
    # Once for all of them: a film has a frame or two thousand, and a cut a hundred stills.
    frames = _frames(film)
    owns, marks = np.stack([_colour_shares(f) for f in frames]), [mark_share(f) for f in frames]
    # The bars beside a photo that is shown whole are black.
    bars = [float((f.max(axis=-1) < _SAME_COLOUR).mean()) for f in frames]
    # The opening title can use the first photo as its background. Measure the photo
    # only while the cut shows it, even when the same colour appears elsewhere.
    times = json.loads((film.parent / "run_metadata.json").read_text())["shot_times"]
    shown = []
    for asset_id in asset_ids:
        if asset_id not in times:
            shown.append([])
            continue
        start, duration = times[asset_id]
        shot = slice(round(start * _FPS), round((start + duration) * _FPS))
        own = owns[shot, _PALETTE.index(COLOURS[asset_id])].tolist()
        alone = [
            mark
            for o, mark, bar in zip(own, marks[shot], bars[shot], strict=True)
            if o > mark > 0 and o + mark + bar > 0.9
        ]
        shown.append(alone if len(alone) >= _FPS / 2 else [])
    return shown


def _aspect(clip: Path) -> tuple[int, int]:
    import cv2

    video = cv2.VideoCapture(str(clip))
    try:
        assert video.isOpened(), clip
        return int(video.get(cv2.CAP_PROP_FRAME_WIDTH)), int(video.get(cv2.CAP_PROP_FRAME_HEIGHT))
    finally:
        video.release()


def _frames(path: Path, rate: int = _FPS, aspect: tuple[int, int] | None = None) -> np.ndarray:
    """A film's frames, small and in colour, `rate` a second.

    A test asks for those of one film many times, and decoding it takes seconds."""
    found = path.stat()
    return _decoded(path, found.st_mtime_ns, found.st_size, rate, aspect)


@lru_cache(maxsize=8)
def _decoded(
    path: Path, _written: int, _size: int, rate: int, aspect: tuple[int, int] | None
) -> np.ndarray:
    width, height = _SIZE
    crop = ""
    if aspect is not None:
        w, h = aspect
        crop = f"crop='min(iw,ih*{w}/{h})':'min(ih,iw*{h}/{w})',"
    filters = f"fps={rate},{crop}scale={width}:{height}"
    raw = subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", filters]
        + ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
        check=True,
    ).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3).astype(np.float32)
    frames.setflags(write=False)
    return frames
