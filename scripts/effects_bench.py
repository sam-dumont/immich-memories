"""What each effect of a film costs to draw on this machine, from the repository's own pictures.

For every effect it draws one unit for each number of pictures, film size and colour, each in a
process of its own, and gives the processor and clock seconds one second of film takes, the peak
memory of everything that runs at once, and the encoder. "In a film" counts that a film mostly
draws a unit twice. What an effect works out once for a unit, before its first frame, stands apart
as "once CPU s". A plain photo of the film is measured beside them. No Immich, library or network, and a home of its own: it never sees your config or
store.

    make effects-bench                                   # this machine as the settings find it
    make effects-bench BENCH_ARGS="--cpu"                # processors alone
    make effects-bench-container                         # the image, 4 processors and 4 GB
    make effects-bench BENCH_ARGS="--json bench.json"

An effect joins by its name in `SAMPLES`, and one with several looks as `effect:look` for each. A cheap one (`cost.COSTS`) that takes more than a plain
photo does is marked and the run fails, but only with `--cpu`: the promise is for processors alone.
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from itertools import product, zip_longest
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from immich_memories.processing.encoding_plan import EncodingPlan

PICTURES = Path(__file__).resolve().parents[1] / "tests/e2e/fixtures/library"
SIZES = {"1080p": (1920, 1080), "1080p-portrait": (1080, 1920), "4k": (3840, 2160)}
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
    # The processor and clock seconds of every `once`.
    prepared: list[tuple[float, float]] = field(default_factory=list)

    @contextmanager
    def once(self) -> Iterator[None]:
        """What a unit works out one time: measured apart from its frames."""
        cpu, clock = _cpu_seconds(), time.perf_counter()
        yield
        self.prepared.append((_cpu_seconds() - cpu, time.perf_counter() - clock))


def _route_map(look: str) -> Callable[[Bench], Path]:
    """A sample of the route map in one look: an invented walk. Without a picture it is the map
    alone, moving as it does for one."""

    def draw(bench: Bench) -> Path:
        import numpy as np

        from immich_memories.photos.animator import upright_srgb
        from immich_memories.route_map import ink, render
        from immich_memories.route_map.motion import Moments
        from immich_memories.route_map.scene import Look, Scene, Stop, Words
        from immich_memories.tracks.figures import figures_of
        from immich_memories.tracks.line import Line
        from immich_memories.tracks.rules import SportFamily

        _tiles_from_pictures()
        shown = [np.asarray(upright_srgb(path, 1600)) for path in bench.pictures.values()]
        if not shown:
            shown = [np.zeros((3, 4, 3), np.uint8)]
            setattr(ink.Card, "draw", lambda *_, **__: None)  # noqa: B010 -- mypy: on purpose
        paint = render.paint

        def painted(*args, **options):
            with bench.once():
                painter = paint(*args, **options)
            if painter.scene.look is not Look(look):
                raise RuntimeError(f"The {look} look was drawn as {painter.scene.look}")
            return painter

        setattr(render, "paint", painted)  # noqa: B010 -- mypy: on purpose
        along = np.arange(0.0, 18_001, 20)
        line = Line(
            along / 1.4,
            46 + along * 0.8 / 111_195,
            8 + 1500 * np.sin(along / 2000) / 77_000,
            500 + 250 * np.sin(along / 1700),
        )
        beat, count = 0.6, len(shown)
        leaves = (4 + 6 * count) * beat
        scene = Scene.of(
            [line],
            [Stop(row, line.metres * at / (count + 1)) for at, row in enumerate(shown, 1)],
            Moments.of([(4 + 6 * n) * beat for n in range(count)], leaves, leaves + 5 * beat),
            look=Look(look),
            colour=(38, 168, 255),
            words=Words("4 May", "18 km"),
            figures=figures_of([line], SportFamily.FOOT),
        )
        width, height = bench.canvas
        return render.render_route_map(
            scene,
            bench.folder / "route.mp4",
            width=width,
            height=height,
            fps=30,
            plan=_plan(bench),
            tiles=True,
        )

    return draw


def _tiles_from_pictures() -> None:
    """Satellite tiles cut from the repository's pictures: a bench asks no server for any."""
    import io

    from PIL import Image

    from immich_memories.titles import map_tiles

    tiles = []
    for path in sorted(PICTURES.glob("*.jpg")):
        with Image.open(path) as picture:
            tile = picture.convert("RGB").resize((256, 256))
        tile.save(kept := io.BytesIO(), "JPEG", quality=85)
        tiles.append(kept.getvalue())

    def download(url: str, *_: object) -> tuple[int, bytes]:
        return 200, tiles[sum(url.encode()) % len(tiles)]

    setattr(map_tiles, "_download", download)  # noqa: B010 -- mypy: on purpose


def _plan(bench: Bench) -> EncodingPlan:
    """How the film encodes a clip it decodes again."""
    from immich_memories.processing.encoding_plan import (
        EncodingRequest,
        HdrTransfer,
        intermediate_encoding_plan,
        resolve_encoding_plan,
    )
    from immich_memories.processing.hardware import (
        HWAccelCapabilities,
        detect_hardware_acceleration,
    )

    found = detect_hardware_acceleration("auto") if bench.hardware else HWAccelCapabilities()
    asked = EncodingRequest("h265", "auto", bench.hardware, "balanced", 23, "mp4")
    transfer = HdrTransfer.HLG if bench.hdr else HdrTransfer.NONE
    return intermediate_encoding_plan(resolve_encoding_plan(asked, found, input_transfer=transfer))


# By effect name, or `effect:look`: draws one unit with every picture of the bench, and returns the clip it made.
SAMPLES: dict[str, Callable[[Bench], Path]] = {
    "route-map:map": _route_map("map"),
    "route-map:paper": _route_map("paper"),
    "route-map:profile": _route_map("profile"),
    "route-map-tilted": _route_map("follow"),
}
# How many pictures a unit is drawn with, where the usual numbers aren't its own.
USUAL_PICTURES = (6, 10, 15)
PICTURES_OF = {"route-map": (0, 1, 3, 5), "route-map-tilted": (0, 1, 3, 5)}
# Looks a film made by processors alone draws at full HD in SDR only: elsewhere it takes a
# lighter one, and what these take there breaks no promise.
_FULL_HD_SDR_ALONE = {"route-map:map", "route-map:profile"}


def effect_of(name: str) -> str:
    """The effect a sample belongs to."""
    return name.partition(":")[0]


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
    width, height = bench.canvas
    params = GenerationParams(
        clips=[],
        output_path=bench.folder / "film.mp4",
        # A film above full HD needs a tier that makes one.
        config=Config(tier="gpu", hardware={"enabled": bench.hardware}, output={"codec": "h265"}),
        output_resolution="4k" if max(bench.canvas) > 1920 else "1080p",
        output_orientation="portrait" if height > width else "landscape",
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


def measured(effect: str, bench: Bench) -> dict[str, float | str]:
    """One drawing, in this process: what it took, and how long the film it made is."""
    before, started = _cpu_seconds(), time.perf_counter()
    film = (_photo if effect == PLAIN else SAMPLES[effect])(bench)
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
    cpu_once, clock_once = (sum(column) for column in zip((0.0, 0.0), *bench.prepared, strict=True))
    return {
        "once_cpu": round(cpu_once, 2),
        "film_seconds": round(seconds, 2),
        "cpu_per_second": round((cpu - cpu_once) / seconds, 2),
        "clock_per_second": round((clock - clock_once) / seconds, 2),
        "codec": f"{stream['codec_name']} {stream.get('color_transfer', '')}".strip(),
    }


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
    """Whether an effect declared cheap takes more than the same second of a plain photo, or more
    memory than it may at full HD."""
    from immich_memories.analysis.dynamic.cost import CHEAP_MEMORY_MB, is_heavy

    if is_heavy(effect_of(str(row["effect"]))):
        return False
    if row["effect"] in _FULL_HD_SDR_ALONE and (row["hdr"] or row["size"] == "4k"):
        return False
    heavier = row["cpu_per_second"] > photo["cpu_per_second"]  # type: ignore[operator]
    return heavier or (row["size"] != "4k" and row["memory_mb"] > CHEAP_MEMORY_MB)  # type: ignore[operator]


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


def _in_a_process(effect: str, count: int, size: str, hdr: bool, args, photos: Path) -> dict:
    task = {"effect": effect, "count": count, "size": size, "hdr": hdr, "cpu": args.cpu}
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
        raise SystemExit(f"{effect}, {count} pictures, {size}: {errors[-2000:]}")
    return json.loads(out.splitlines()[-1]) | {"memory_mb": round(most)}


def _run_task(task: dict, photos: Path) -> dict:
    pictures = sorted(photos.glob("*.jpg"))[: task["count"]]
    with tempfile.TemporaryDirectory(prefix="effects-bench-") as folder:
        bench = Bench(
            {path.stem: path for path in pictures},
            SIZES[task["size"]],
            task["hdr"],
            not task["cpu"],
            Path(folder),
        )
        return measured(task["effect"], bench)


def _machine(cpu: bool) -> str:
    from immich_memories.analysis.dynamic.cost import rendering_machine
    from immich_memories.config.loader import Config
    from immich_memories.processing.hardware import detect_hardware_acceleration

    config = Config(hardware={"enabled": not cpu})
    encoder = "none" if cpu else detect_hardware_acceleration(config.hardware.backend).backend
    return f"{rendering_machine(config)}, video encoder {encoder}"


# A film draws a unit once for its length and again when that lands on the song's beat; a photo of
# the film is drawn once.
_HEAD = (
    "effect", "pictures", "size", "colour",
    "once CPU s", "CPU s/s", "in a film", "clock s/s", "memory MB", "codec", "",
)  # fmt: skip


def table(rows: Sequence[Mapping[str, object]]) -> str:
    lines = [_HEAD] + [
        (
            str(row["effect"]),
            str(row["pictures"]),
            str(row["size"]),
            "HDR" if row["hdr"] else "SDR",
            f"{row['once_cpu']:.2f}",
            f"{row['cpu_per_second']:.2f}",
            f"{row['cpu_per_second'] * (1 if row['effect'] == PLAIN else 2):.2f}",
            f"{row['clock_per_second']:.2f}",
            str(row["memory_mb"]),
            str(row["codec"]),
            "TOO MUCH FOR A CHEAP EFFECT" if row["too_much"] else "",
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--effects", nargs="*", default=sorted(SAMPLES), choices=sorted(SAMPLES))
    parser.add_argument("--pictures", nargs="*", type=int, help="instead of each effect's own")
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
    rows, plain = [], {}
    with sealed() as home:
        machine = _machine(args.cpu)
        print(f"Machine: {machine}")
        photos = home / "photos"
        photos.mkdir()
        asked = [(PLAIN, 1)]
        for name in args.effects:
            counts = args.pictures or PICTURES_OF.get(effect_of(name), USUAL_PICTURES)
            asked += product([name], counts)
        phone_pictures(max(count for _, count in asked), photos)
        for (effect, count), size, colour in product(asked, args.sizes, args.colours):
            hdr = colour == "hdr"
            row = {"effect": effect, "pictures": count, "size": size, "hdr": hdr}
            row |= _in_a_process(effect, count, size, hdr, args, photos)
            if effect == PLAIN:
                plain[size, hdr] = row
            rows.append(row | {"too_much": args.cpu and too_much(row, plain[size, hdr])})
    print(table(rows))
    if args.json:
        args.json.write_text(json.dumps({"machine": machine, "rows": rows}, indent=2) + "\n")
    return int(any(row["too_much"] for row in rows))


if __name__ == "__main__":
    sys.exit(main())
