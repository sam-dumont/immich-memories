"""What each effect of a film costs to draw on this machine, from the repository's own pictures.

For every effect it draws one unit for each number of pictures, film size and colour, each in a
process of its own, and gives the processor and clock seconds one second of film takes, the peak
memory of everything that runs at once, and the encoder. "In a film" counts that a film mostly
draws a unit twice. Each join also reports the extra clock seconds for the whole sample film
over plain cuts of the same shots at the same length. Groups, ramps and maps are timed alone.
The bench runs offline with its own home, away from your config and store.

    make effects-bench                                   # this machine as the settings find it
    make effects-bench BENCH_ARGS="--cpu"                # processors alone
    make effects-bench-container                         # the image, 4 processors and 4 GB
    make effects-bench BENCH_ARGS="--json bench.json"

An effect joins by its name in `SAMPLES`. One that takes more than its level says (`cost.LEVELS`)
is marked and the run fails, but only with `--cpu`: the promise is for processors alone.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import resource
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from itertools import product, zip_longest
from pathlib import Path
from typing import Any

PICTURES = Path(__file__).resolve().parents[1] / "tests/e2e/fixtures/library"
SIZES = {
    "1080p": (1920, 1080),
    "1080p-portrait": (1080, 1920),
    "1080p-square": (1080, 1080),
    "4k": (3840, 2160),
    "4k-portrait": (2160, 3840),
}
# A phone's photo: the fixtures are scaled up to it, so that decoding counts as it does for real.
_PHOTO_SIDE = 4032


@dataclass(frozen=True, slots=True)
class Bench:
    """What a sample draws from: phone-sized pictures by name, a canvas, a colour, a folder."""

    pictures: Mapping[str, Path]
    canvas: tuple[int, int]
    hdr: bool
    hardware: bool
    folder: Path
    # What kind of shots a join stands between; empty for anything else.
    between: tuple[str, ...] = ()


PHOTO, VIDEO = "photo", "video"
SPEED_RAMP = "speed-ramp"
LIVE_HOLD = "live_hold"
PARALLAX = "parallax"
CHAIN = "chain"
SPLIT = "split"
# The shots each join is made between, by its name: it never stands between two others.
BETWEEN: Mapping[str, tuple[tuple[str, str], ...]] = {
    "whip": ((PHOTO, PHOTO), (PHOTO, VIDEO), (VIDEO, VIDEO)),
    "punch": ((PHOTO, PHOTO), (PHOTO, VIDEO), (VIDEO, VIDEO)),
    "colour": ((PHOTO, PHOTO), (VIDEO, PHOTO)),
    "inset": ((PHOTO, PHOTO),),
    "opening": ((PHOTO, PHOTO),),
    "crossing": ((VIDEO, VIDEO),),
    "carry_on": ((VIDEO, VIDEO),),
}
GROUPS = (
    "wall", "mosaic", "carousel", "cloud", "large_and_small", "quick_stills", "inset_run",
    "inset_burst", "one_person", "face_run", "burst", "stack", SPLIT,
)  # fmt: skip
# What the same two shots take with nothing drawn between them.
CUT = "plain cut"
_LONG_CUT = "plain cut (long)"
SHOT_SECONDS = 2.0
# The walk through an opening takes nearly two before its cut, and somebody who walks on needs more
# than one and a half after it.
LONG_SHOTS = dict.fromkeys(("opening", "carry_on", _LONG_CUT), 4.0)
_FILE_SECONDS = 6.5
# What a join knows about its two pictures: an ellipse in the middle, a level horizon through it,
# and a pole that passes from right to left.
_MARKS: Mapping[str, Any] = {
    "outline": [
        (0.5 + 0.25 * math.cos(n * math.pi / 24), 0.5 + 0.3 * math.sin(n * math.pi / 24))
        for n in range(48)
    ],
    "horizon": (0.5, 0.5),
    "next_horizon": (0.45, 0.45),
    "track": [(-20, (1.1, 1.0), (1.2, 1.1)), (20, (-0.1, -0.2), (0.0, -0.1))],
}


def _walker_marks() -> dict[str, Any]:
    """Somebody in the middle of both videos."""
    import numpy as np

    from immich_memories.processing.join_carry_on import packed_outline

    first, last = -30, 28
    outline = packed_outline(np.full((32, 32), 4.0, np.float32))
    one = {
        "boxes": [[k, 0.4, 0.35, 0.6, 0.8] for k in range(first - 2, last + 3, 2)],
        "outlines": [[k, outline] for k in range(first - 4, last + 5, 4)],
    }
    return {"before": one, "after": one, "zooms": [1.1, 1.2], "spot": [0.5, 0.575]}


def _two_shots(bench: Bench) -> None:
    """The clips a join is drawn between, as files of the film. Made before the clock starts."""
    from immich_memories.processing.hdr_utilities import get_colorspace_filter

    width, height = bench.canvas
    form = "yuv420p10le" if bench.hdr else "yuv420p"
    colour = get_colorspace_filter("hlg" if bench.hdr else "sdr")
    for at, (kind, picture) in enumerate(zip(bench.between, bench.pictures.values(), strict=False)):
        # A photo's clip stands still; every pixel of a video moves.
        room = 1.2 if kind == VIDEO else 1.0
        large = f"{round(width * room)}:{round(height * room)}"
        moves = f"crop={width}:{height}"
        if kind == VIDEO:
            moves += f":x='(iw-ow)*t/{_FILE_SECONDS}':y='(ih-oh)*t/{_FILE_SECONDS}'"
        look = f"scale={large}:force_original_aspect_ratio=increase,{moves},format={form}{colour}"
        subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
            [
                "ffmpeg",
                "-v",
                "error",
                "-loop",
                "1",
                "-framerate",
                "30",
                "-t",
                str(_FILE_SECONDS),
                "-i",
                picture,
            ]
            + ["-vf", look, "-c:v", "libx265" if bench.hdr else "libx264", "-preset", "ultrafast"]
            + ["-pix_fmt", form, bench.folder / f"shot-{at}.mp4"],
            check=True,
            stderr=subprocess.DEVNULL,
        )


def _join(effect: str) -> Callable[[Bench], Path]:
    """A film of two shots in turn with nothing but this join, assembled as the app does it."""

    def draw(bench: Bench) -> Path:
        from immich_memories.processing.assembly_config import (
            AssemblyClip,
            AssemblySettings,
            standalone_assembly_encoding_plan,
        )
        from immich_memories.processing.drawn_joins import DrawnJoin
        from immich_memories.processing.encoding_plan import HdrTransfer
        from immich_memories.processing.join_views import FittedPicture
        from immich_memories.processing.video_assembler import VideoAssembler

        width, height = bench.canvas
        plan = replace(
            standalone_assembly_encoding_plan(),
            target_transfer=HdrTransfer.HLG if bench.hdr else HdrTransfer.NONE,
        )
        options = {"seed": 7, "side": 1, "tilt": 3.0, "faces": [], "picture": width / height}
        options |= {"following": options["picture"], **_MARKS}
        if effect == "carry_on":
            options |= _walker_marks()
        seconds, whole = LONG_SHOTS.get(effect, SHOT_SECONDS), FittedPicture(1.0, 1.0)
        # Cut to cut, each shot shows long enough for the longest join and the start of the next;
        # its file has more on both sides, as a shot's has in a film.
        clips = [
            AssemblyClip(
                bench.folder / f"shot-{n % 2}.mp4", seconds, asset_id=f"shot-{n}",
                outgoing_transition="cut", input_seek=1.5, head_reach=1.5, tail_reach=1.0,
                is_photo=bench.between[n % 2] == PHOTO, place=whole,
                drawn_join=None if effect in _CONTROLS else DrawnJoin(effect, f"shot-{n + 1}", options),
            )
            for n in range(8)
        ]  # fmt: skip
        settings = AssemblySettings(
            encoding_plan=plan, auto_resolution=False, target_resolution=bench.canvas
        )
        return VideoAssembler(settings).assemble(clips, bench.folder / "film.mp4")

    return draw


def _speed_ramp(bench: Bench) -> Path:
    """A moving video at the speeds of a ramp, for as long as a film shows one."""
    from immich_memories.processing.speed_ramp import draw_ramp

    keys = [(0.7, 1.0), (1.0, 1.0), (1.25, 2.4), (2.6, 2.4), (2.85, 0.38), (3.4, 0.38), (3.65, 1.0)]
    film = bench.folder / "film.mp4"
    draw_ramp(bench.folder / "shot-0.mp4", [*keys, (4.4, 1.0)], film, fps=30, fits=bench.canvas)
    return film


def _live_hold(bench: Bench) -> Path:
    """A three-second Live Photo with a 1.2 second hold on its first frame."""
    from immich_memories.generate_live_hold import hold_first_frame
    from immich_memories.processing.assembly_config import AssemblyClip

    film = bench.folder / "film.mp4"
    clip = AssemblyClip(bench.folder / "shot-0.mp4", duration=3.0)
    hold_first_frame(clip, film, 1.2, hardware=bench.hardware)
    return film


def _parallax(bench: Bench) -> Path:
    """One photo with a synthetic depth ramp, tilted away from the camera."""
    import numpy as np

    from immich_memories.analysis.facts.framing_target import PictureFaces
    from immich_memories.config.loader import Config
    from immich_memories.generate_groups import Loaded
    from immich_memories.generate_parallax import encode_parallax
    from immich_memories.photos.photo_pipeline import film_still
    from immich_memories.processing.encoding_plan import HdrTransfer
    from immich_memories.processing.hardware import (
        HWAccelCapabilities,
        detect_hardware_acceleration,
    )

    path = next(iter(bench.pictures.values()))
    still = film_still(
        path,
        bench.canvas,
        bench.folder,
        film_transfer=HdrTransfer.HLG if bench.hdr else HdrTransfer.NONE,
        encoding_config=Config(hardware={"enabled": bench.hardware}, output={"codec": "h265"}),
        capabilities=detect_hardware_acceleration() if bench.hardware else HWAccelCapabilities(),
    )
    if still is None:
        raise RuntimeError("The parallax photo could not be read")
    depth = np.tile(np.linspace(0, 1, 512, dtype=np.float32), (384, 1))
    film = bench.folder / "film.mp4"
    encode_parallax(
        Loaded(path.stem, still, PictureFaces()),
        depth,
        film,
        bench.canvas,
        seconds=3.0,
        fps=30,
        seed=7,
        hardware=bench.hardware,
    )
    return film


def _chain(bench: Bench) -> Path:
    """Three two-beat pieces taken from different windows of a moving video."""
    from immich_memories.generate_chain import play_chain
    from immich_memories.processing.assembly_config import (
        AssemblySettings,
        standalone_assembly_encoding_plan,
    )
    from immich_memories.processing.encoding_plan import HdrTransfer

    plan = replace(
        standalone_assembly_encoding_plan(),
        target_transfer=HdrTransfer.HLG if bench.hdr else HdrTransfer.NONE,
        pixel_format="yuv420p10le" if bench.hdr else "yuv420p",
    )
    film = bench.folder / "film.mp4"
    windows = [(bench.folder / "shot-0.mp4", at, at + 1.25) for at in (0.5, 2.5, 4.5)]
    play_chain(windows, film, AssemblySettings(plan), bench.canvas)
    return film


def _group(kind: str) -> Callable[[Bench], Path]:
    """Time groups as the planner does. A split uses two photos of the film, a run of one person
    none. The other kinds use one and fill the remaining places with extra pictures."""

    def draw(bench: Bench) -> Path:
        from datetime import UTC, datetime, timedelta

        from immich_memories.analysis.dynamic import many_pictures as planned
        from immich_memories.analysis.dynamic.cut import CutShot
        from immich_memories.analysis.dynamic.face_passage import face_unit
        from immich_memories.analysis.dynamic.person_passage import person_unit
        from immich_memories.analysis.dynamic.split_pair import pair_unit
        from immich_memories.analysis.dynamic.timing import PLANNED_BEAT_SECONDS as BEAT
        from immich_memories.analysis.dynamic.units import Picture
        from immich_memories.analysis.structure.group_material import (
            ExtraPicture,
            FacesInTime,
            PersonRun,
        )
        from immich_memories.api.models import Asset, AssetType, VideoClipInfo
        from immich_memories.config.loader import Config
        from immich_memories.generate import GenerationParams
        from immich_memories.generate_dynamic import Studio, UnitToDraw
        from immich_memories.generate_extra_pictures import PictureFile
        from immich_memories.generate_face_run import draw_face_run
        from immich_memories.generate_groups import draw_group
        from immich_memories.processing.assembly_config import (
            AssemblyClip,
            AssemblySettings,
            standalone_assembly_encoding_plan,
        )
        from immich_memories.processing.encoding_plan import HdrTransfer
        from immich_memories.processing.face_run import FACE_RUN, Face
        from immich_memories.processing.group_grids import ONE_PERSON, most_shown

        day = datetime(2030, 7, 1, 12, tzinfo=UTC)
        assets = {
            name: Asset(
                id=name, type=AssetType.IMAGE, fileCreatedAt=day, fileModifiedAt=day,
                updatedAt=day, originalFileName=path.name,
            )
            for name, path in bench.pictures.items()
        }  # fmt: skip
        # Where the run keeps its photos: under the picture's id, beside the drawings.
        photos, drawings = bench.folder / "photos", bench.folder / "drawings"
        photos.mkdir()
        drawings.mkdir()
        for name, path in bench.pictures.items():
            (photos / f"{name}{path.suffix}").symlink_to(path)
        first, *between = list(bench.pictures)[
            : None if kind == FACE_RUN else most_shown(kind, len(bench.pictures))
        ]
        extras = [
            ExtraPicture(name, day + timedelta(minutes=n), "", 1, first, "period", "", False, 1.0, "unknown")
            for n, name in enumerate(between)
        ]  # fmt: skip
        look = {"seed": 7, "way": 1, "tilt": 7.5}
        if kind == FACE_RUN:
            places = dict.fromkeys(
                bench.pictures, Face(((0.45, 0.4), (0.55, 0.4)), 0.5, (8.0, 12.0))
            )
            unit = face_unit(FacesInTime(tuple(extras), first, places))
        elif kind == SPLIT:
            unit = pair_unit(CutShot(first, 4), CutShot(between[0], 4), look)
        elif kind == ONE_PERSON:
            taken = ExtraPicture(first, day, "", 1, "", "period", "", False, 1.0, "unknown")
            body = (0.4, 0.1, 0.6, 0.95)
            unit = person_unit(PersonRun((taken, *extras), (body,) * (len(extras) + 1)))
        else:
            unit = planned.group_unit(kind, Picture(first), extras, look)
        beats = unit.needs[0].comfortable
        transfer = HdrTransfer.HLG if bench.hdr else HdrTransfer.NONE
        params = GenerationParams(
            clips=[VideoClipInfo(asset=assets[name]) for name in unit.chosen or (first,)],
            output_path=bench.folder / "film.mp4",
            config=Config(hardware={"enabled": bench.hardware}, output={"codec": "h265"}),
            photo_fps=30,
            photo_transfer=transfer,
        )
        plan = replace(standalone_assembly_encoding_plan(), target_transfer=transfer)
        studio = Studio(
            params,
            AssemblySettings(encoding_plan=plan, target_resolution=bench.canvas),
            drawings,
            {name: PictureFile(assets[name], bench.pictures[name]) for name in (first, *between)},
        )
        asked = UnitToDraw(
            replace(unit, beats=beats),
            beats * BEAT,
            tuple(None if row.enters is None else row.enters * BEAT for row in unit.pictures),
            None if unit.leaves is None else unit.leaves * BEAT,
        )
        clips = [
            AssemblyClip(photos / name, 4.0, asset_id=name, is_photo=True) for name in unit.chosen
        ]
        draw = draw_face_run if kind == FACE_RUN else draw_group
        return draw(asked, clips, studio).path

    return draw


def _route(*, tilted: bool) -> Callable[[Bench], Path]:
    """The map of an invented day out, on an invented ground, which needs no network.
    Painting the real one, and fetching it, comes on top once a map."""

    def draw(bench: Bench) -> Path:
        import numpy as np

        from immich_memories.processing.assembly_config import standalone_assembly_encoding_plan
        from immich_memories.processing.encoding_plan import HdrTransfer, intermediate_encoding_plan
        from immich_memories.route_map.block import Graph, Row
        from immich_memories.route_map.course import Course, Plane
        from immich_memories.route_map.journey import Moment, Ride
        from immich_memories.route_map.pace import MAP_SECONDS
        from immich_memories.route_map.painter import Painter, Said
        from immich_memories.route_map.plane import Grid
        from immich_memories.route_map.render import render_route
        from immich_memories.route_map.terrain import PLAINS, Terrain
        from immich_memories.tracks.line import Line

        along = np.arange(0, 60_000, 25.0)
        line = Line(
            along / 6, -30 + along / 140_000, -20 + 0.05 * np.sin(along / 9_000),
            400 + 250 * np.sin(along / 5_000),
        )  # fmt: skip
        course = Course.of([line], Plane.around([line]))
        moment = Moment(20_000.0, 50_000.0, MAP_SECONDS, seed=7, tilted=tilted)
        ride = Ride(
            course, moment, PLAINS, bench.canvas, 30, lambda x, _y: np.zeros(np.shape(np.atleast_1d(x)))
        )  # fmt: skip
        left, top, right, bottom = course.box
        by = max(right - left, bottom - top)
        grid = Grid.over((left - by, top - by, right + by, bottom + by), 3 * by / 1400)
        flat = np.zeros((grid.rows, grid.columns), np.float32)
        paper = np.full((*flat.shape, 3), 225, np.uint8)
        # Two graphs beside it, as on most outings.
        graph = Graph(course.along, 0.5 + 0.5 * np.sin(course.along / 5_000))
        rows = [Row(lambda metre: f"{metre / 1000:.0f} km", "60 km")]
        rows += [Row(lambda metre: f"{metre / 50:.0f} m", "+640 m", graph)] * 2
        said = Said(rows, "From open map data")
        plan = replace(
            standalone_assembly_encoding_plan(),
            target_transfer=HdrTransfer.HLG if bench.hdr else HdrTransfer.NONE,
        )
        painter = Painter(ride, Terrain(grid, flat, paper, PLAINS), said)
        return render_route(painter, bench.folder / "map.mp4", intermediate_encoding_plan(plan))

    return draw


# Drawn from no picture at all, so measured once whatever their number.
ROUTES = {"route-tilted": _route(tilted=True), "route-above": _route(tilted=False)}
# By effect name: draws one unit with every picture of the bench, and returns the clip it made.
SAMPLES: dict[str, Callable[[Bench], Path]] = {
    **{effect: _join(effect) for effect in BETWEEN},
    **{kind: _group(kind) for kind in GROUPS},
    **ROUTES,
    SPEED_RAMP: _speed_ramp,
    LIVE_HOLD: _live_hold,
    PARALLAX: _parallax,
    CHAIN: _chain,
}
# What is drawn from one shot of its own, and the kind of shot.
ALONE: Mapping[str, tuple[str, ...]] = {
    SPEED_RAMP: (VIDEO,),
    LIVE_HOLD: (VIDEO,),
    PARALLAX: (PHOTO,),
    CHAIN: (VIDEO,),
}


def _shape(canvas: tuple[int, int]) -> str:
    width, height = canvas
    return "square" if width == height else "portrait" if height > width else "landscape"


def _photo(bench: Bench) -> Path:
    """The first picture as the film shows one photo on its own."""
    from datetime import UTC, datetime

    from immich_memories.api.models import Asset, AssetType, VideoClipInfo
    from immich_memories.config.loader import Config
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_photos import render_photo_as_clip
    from immich_memories.processing.encoding_plan import HdrTransfer

    day = datetime(2030, 7, 1, 12, tzinfo=UTC)
    path = next(iter(bench.pictures.values()))
    asset = Asset(
        id=path.stem, type=AssetType.IMAGE, fileCreatedAt=day, fileModifiedAt=day,
        updatedAt=day, originalFileName=path.name,
    )  # fmt: skip
    params = GenerationParams(
        clips=[],
        output_path=bench.folder / "film.mp4",
        # A film above full HD needs a tier that makes one.
        config=Config(tier="gpu", hardware={"enabled": bench.hardware}, output={"codec": "h265"}),
        output_resolution="4k" if max(bench.canvas) > 1920 else "1080p",
        output_orientation=_shape(bench.canvas),
        photo_fps=30,
        photo_transfer=HdrTransfer.HLG if bench.hdr else HdrTransfer.NONE,
    )
    clip = render_photo_as_clip(
        VideoClipInfo(asset=asset), params, bench.folder, source_path=path, duration_seconds=5.0
    )
    if clip is None:
        raise RuntimeError("The plain photo was not drawn")
    return clip.path


# What the film draws anyway, to compare with.
PLAIN = "(a photo)"
_CONTROLS = {PLAIN: _photo, CUT: _join(CUT), _LONG_CUT: _join(_LONG_CUT)}


def _plain_cut(effect: str) -> str:
    return _LONG_CUT if effect in LONG_SHOTS else CUT


def measured(effect: str, bench: Bench) -> dict[str, float | str]:
    """One drawing, in this process: what it took, and how long the film it made is."""
    before, started = _cpu_seconds(), time.perf_counter()
    film = _drawing_of(effect)(bench)
    clock, cpu = time.perf_counter() - started, _cpu_seconds() - before
    stream = json.loads(
        subprocess.run(  # noqa: S603 -- fixed ffprobe argv
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries"]
            + ["stream=width,height,duration,color_transfer,codec_name", "-of", "json", str(film)],
            capture_output=True,
            check=True,
        ).stdout
    )["streams"][0]
    if (stream["width"], stream["height"]) != bench.canvas:
        raise RuntimeError(f"{effect} drew another size than asked")
    seconds = float(stream["duration"])
    return {
        "film_seconds": round(seconds, 2),
        "cpu_per_second": round(cpu / seconds, 2),
        "clock_seconds": clock,
        "clock_per_second": round(clock / seconds, 2),
        "codec": f"{stream['codec_name']} {stream.get('color_transfer', '')}".strip(),
    }


def _drawing_of(effect: str) -> Callable[[Bench], Path]:
    return _CONTROLS.get(effect) or SAMPLES[effect]


def _cpu_seconds() -> float:
    return sum(
        used.ru_utime + used.ru_stime
        for used in map(resource.getrusage, (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN))
    )


def _memory(root: int) -> float:
    """What a process and everything it started hold now, in MB.

    Their own peaks don't tell: on Linux a process starts with the peak of the one that started
    it.
    """
    # 'resident' is in kilobytes on both systems, and slim images have no `ps`.
    if Path("/proc/self/stat").exists():
        rows = []
        for stat in Path("/proc").glob("[0-9]*/stat"):
            with suppress(OSError):
                fields = stat.read_text().rpartition(")")[2].split()
                kilobytes = int(fields[21]) * resource.getpagesize() // 1024
                rows.append((int(stat.parent.name), int(fields[1]), kilobytes))
    else:
        listed = subprocess.run(["ps", "-axo", "pid=,ppid=,rss="], capture_output=True, text=True)  # noqa: S603, S607
        rows = [tuple(map(int, line.split())) for line in listed.stdout.splitlines()]
    family = {root}
    while more := {pid for pid, parent, _ in rows if parent in family} - family:
        family |= more
    return sum(kilobytes for pid, _, kilobytes in rows if pid in family) / 1024


def too_much(row: Mapping[str, object], photo: Mapping[str, object]) -> bool:
    """Whether an effect takes more than its level says: as much as the same second of a plain
    photo when it is light, twice that when it is medium, and no more memory than a light one may
    at full HD."""
    from immich_memories.analysis.dynamic.cost import LIGHT_MEMORY_MB, Level, level_of

    if row["effect"] in _CONTROLS:
        return False
    in_4k = str(row["size"]).startswith("4k")
    level = level_of(str(row["effect"]), in_4k=in_4k)
    if level is Level.HEAVY:
        return False
    heavier = row["cpu_per_second"] > level * photo["cpu_per_second"]  # type: ignore[operator]
    return heavier or (not in_4k and row["memory_mb"] > LIGHT_MEMORY_MB)  # type: ignore[operator]


def phone_pictures(count: int, folder: Path) -> list[Path]:
    """Fixture pictures as large as a phone takes them, upright and wide ones in turn: a group of
    one shape only doesn't fit every screen."""
    from PIL import Image, ImageOps

    shapes: dict[bool, list[tuple[str, Image.Image]]] = {True: [], False: []}
    for source in sorted(PICTURES.glob("*.jpg")):
        with Image.open(source) as opened:
            picture = ImageOps.exif_transpose(opened).convert("RGB")
        shapes[picture.height > picture.width].append((source.stem, picture))
    in_turn = [row for pair in zip_longest(*shapes.values()) for row in pair if row]
    made = []
    for at, (name, picture) in enumerate(in_turn[:count]):
        scale = _PHOTO_SIDE / max(picture.size)
        size = (round(picture.width * scale), round(picture.height * scale))
        made.append(folder / f"{at:02}-{name}.jpg")
        picture.resize(size).save(made[-1], quality=90)
    return made


def _in_a_process(effect: str, of, size: str, hdr: bool, args, photos: Path) -> dict:
    between = () if isinstance(of, int) else of
    count = of if isinstance(of, int) else len(of)
    task = {
        "effect": effect,
        "count": count,
        "between": between,
        "size": size,
        "hdr": hdr,
        "cpu": args.cpu,
    }
    env = os.environ | ({"IMMICH_FORCE_CPU": "1"} if args.cpu else {})
    with subprocess.Popen(  # noqa: S603 -- this script again
        [sys.executable, __file__, "--photos", str(photos), "--task", json.dumps(task)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    ) as drawing:
        most = 0.0
        while drawing.poll() is None:
            most = max(most, _memory(drawing.pid))
            time.sleep(0.05)
        out, errors = drawing.communicate()
    if drawing.returncode:
        raise SystemExit(f"{effect}, {_shown(of)}, {size}: {errors[-2000:]}")
    return json.loads(out.splitlines()[-1]) | {"memory_mb": round(most)}


def _shown(of) -> str:
    return f"{of} pictures" if isinstance(of, int) else "-".join(of)


def _run_task(task: dict, photos: Path) -> dict:
    files = sorted(photos.glob("*.jpg"))
    if task["effect"] == SPLIT:
        # phone_pictures alternates upright and wide. Take two of the opposite shape.
        width, height = SIZES[task["size"]]
        files = files[int(width < height) :: 2]
    pictures = files[: task["count"]]
    with tempfile.TemporaryDirectory(prefix="effects-bench-") as folder:
        bench = Bench(
            {path.stem: path for path in pictures},
            SIZES[task["size"]],
            task["hdr"],
            not task["cpu"],
            Path(folder),
            tuple(task["between"]),
        )
        if bench.between:
            _two_shots(bench)
        return measured(task["effect"], bench)


def _machine(cpu: bool) -> str:
    from immich_memories.analysis.dynamic.cost import has_graphics_chip
    from immich_memories.config.loader import Config
    from immich_memories.processing.hardware import detect_hardware_acceleration

    config = Config(hardware={"enabled": not cpu})
    encoder = "none" if cpu else detect_hardware_acceleration(config.hardware.backend).backend
    return f"{'gpu' if has_graphics_chip(config) else 'cpu'}, video encoder {encoder}"


# A film draws a unit once for its length and again when that lands on the song's beat; a photo of
# the film and a join are drawn once.
_HEAD = (
    "effect", "of", "size", "colour",
    "CPU s/s", "in a film", "over a cut", "clock s/s", "extra clock s", "memory MB", "codec", "",
)  # fmt: skip


def table(rows: Sequence[Mapping[str, object]]) -> str:
    lines = [_HEAD] + [
        (
            str(row["effect"]),
            _shown(row["pictures"]),
            str(row["size"]),
            "HDR" if row["hdr"] else "SDR",
            f"{row['cpu_per_second']:.2f}",
            f"{row['cpu_per_second'] * (2 if isinstance(row['pictures'], int) and row['effect'] != PLAIN else 1):.2f}",
            f"{row['over_a_cut']:+.2f}" if "over_a_cut" in row else "",
            f"{row['clock_per_second']:.2f}",
            f"{row['clock_over_cut_seconds']:+.2f}" if "clock_over_cut_seconds" in row else "",
            str(row["memory_mb"]),
            str(row["codec"]),
            "MORE THAN ITS LEVEL SAYS" if row["too_much"] else "",
        )
        for row in rows
    ]
    widths = [max(len(line[n]) for line in lines) for n in range(len(_HEAD))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(line, widths, strict=True)).rstrip()
        for line in lines
    )


@contextmanager
def sealed() -> Iterator[Path]:
    """A home of the bench's own, given up at the end: the app reads its config and store, and
    keeps its caches, under the account's. The app may only be imported in here."""
    before = dict(os.environ)
    with tempfile.TemporaryDirectory(prefix="effects-bench-") as folder:
        for name in before:
            if name.startswith("IMMICH_MEMORIES_"):
                del os.environ[name]
        os.environ["HOME"] = folder
        try:
            yield Path(folder)
        finally:
            os.environ.clear()
            os.environ.update(before)


def what_to_measure(effects: Sequence[str], pictures: Sequence[int]) -> list[tuple[str, Any]]:
    """Each effect with what it is made of: numbers of pictures, or the shots it is drawn from.
    What it is compared with comes first."""
    joins = [effect for effect in effects if effect in BETWEEN]
    cuts = sorted({(_plain_cut(effect), pair) for effect in joins for pair in BETWEEN[effect]})
    groups = [effect for effect in effects if effect not in {*BETWEEN, *ROUTES, *ALONE, SPLIT}]
    return [
        (PLAIN, 1),
        *cuts,
        *((effect, pair) for effect in joins for pair in BETWEEN[effect]),
        *((effect, 0) for effect in effects if effect in ROUTES),
        *((effect, ALONE[effect]) for effect in effects if effect in ALONE),
        *((effect, 2) for effect in effects if effect == SPLIT),
        *product(groups, pictures),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--effects", nargs="*", default=sorted(SAMPLES), choices=sorted(SAMPLES))
    parser.add_argument("--pictures", nargs="*", type=int, default=[9, 12, 20])
    parser.add_argument("--sizes", nargs="*", default=list(SIZES), choices=list(SIZES))
    parser.add_argument("--colours", nargs="*", default=["sdr", "hdr"], choices=["sdr", "hdr"])
    parser.add_argument("--cpu", action="store_true", help="processors alone")
    parser.add_argument("--json", type=Path, help="also write the rows here")
    parser.add_argument("--photos", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--task", type=json.loads, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.task:
        print(json.dumps(_run_task(args.task, args.photos)))
        return 0
    if not args.effects:
        print("This version has no effects to measure.")
        return 0
    rows, plain, asked = [], {}, what_to_measure(args.effects, args.pictures)
    with sealed() as home:
        machine = _machine(args.cpu)
        print(f"Machine: {machine}")
        photos = home / "photos"
        photos.mkdir()
        phone_pictures(max(4 if SPLIT in args.effects else 2, *args.pictures), photos)
        for (effect, of), size, colour in product(asked, args.sizes, args.colours):
            if effect == SPLIT and _shape(SIZES[size]) == "square":
                continue
            hdr = colour == "hdr"
            row = {"effect": effect, "pictures": of, "size": size, "hdr": hdr}
            row |= _in_a_process(effect, of, size, hdr, args, photos)
            if effect in _CONTROLS:
                plain[size, hdr, effect, of] = row
            elif effect in BETWEEN:
                cut = plain[size, hdr, _plain_cut(effect), of]
                if row["film_seconds"] != cut["film_seconds"]:
                    raise RuntimeError(f"{effect} and its plain cut differ in length")
                row["over_a_cut"] = round(row["cpu_per_second"] - cut["cpu_per_second"], 2)
                row["clock_over_cut_seconds"] = round(
                    row["clock_seconds"] - cut["clock_seconds"], 2
                )
            rows.append(row | {"too_much": args.cpu and too_much(row, plain[size, hdr, PLAIN, 1])})
    print(table(rows))
    if args.json:
        args.json.write_text(json.dumps({"machine": machine, "rows": rows}, indent=2) + "\n")
    return int(any(row["too_much"] for row in rows))


if __name__ == "__main__":
    sys.exit(main())
