"""What the film tests of groups share: how a film is steered, and how one is looked at."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import replace
from pathlib import Path

import numpy as np

from immich_memories.analysis.dynamic.many_pictures import CLOSES, OPENS, SHOWN, SPARE
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.operations.cut_revisions import CutEdits, save_revision
from tests.e2e.fake_library import LIBRARY
from tests.integration.features.film_slice import (
    COLOURS,
    FilmSlice,
    colour_share,
)

# WHY: the seed draws which kind a film gets; a film of each is wanted, whatever the library is.
_ONLY = """
from immich_memories.analysis.dynamic import many_pictures
many_pictures.KINDS = ({kind!r},)
"""


# WHY: these want an upright photo of the film's own on an upright screen. The library's days with
# many pictures only gave this film wide ones, and pictures of different days don't fill a group.
_UPRIGHT = """
from immich_memories.analysis.structure import extra_pictures, group_material
group_material.shape_of = extra_pictures.shape_of = lambda _asset: "portrait"
"""


_WANT_UPRIGHT = {"wall"}


_FILM = (
    "--memory-type", "year_in_review", "--year", LIBRARY[0].taken_at[:4],
    "--duration", "60", "--include-photos",
)  # fmt: skip


def _only(kind: str, orientation: str = "portrait") -> str:
    upright = orientation == "portrait" and kind in _WANT_UPRIGHT
    return _ONLY.format(kind=kind) + (_UPRIGHT if upright else "")


def _groups(made: FilmSlice) -> list[Unit]:
    groups = [unit for unit in made.plan.units if unit.kind == "group"]
    assert groups, made.result.explain()
    return groups


def _full_screen(unit: Unit) -> dict[str, str]:
    """The photos of the film the group opens on and ends on."""
    return {row.options[SHOWN]: row.asset_id for row in unit.pictures if SHOWN in row.options}


def _frame(made: FilmSlice, second: float) -> np.ndarray:
    """One frame of the finished film, fine enough for the smallest picture of a full wall.

    Its pixels are picked, not averaged: a white border averaged with what lies beside it makes
    a colour that may be another picture's.
    """
    side = 96
    command = ["ffmpeg", "-v", "error", "-ss", f"{second:.3f}", "-i", str(made.film)]
    command += ["-frames:v", "1", "-vf", f"scale={side}:{side}:flags=neighbor"]
    command += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    pixels = subprocess.run(command, capture_output=True, check=True).stdout
    return np.frombuffer(pixels, np.uint8).reshape(side, side, 3).astype(np.int16)


def _length(made: FilmSlice) -> float:
    command = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]
    return float(subprocess.run([*command, str(made.film)], capture_output=True).stdout)


def _colours(pictures: Iterable[str]) -> set[tuple[int, ...]]:
    return {COLOURS[asset_id] for asset_id in pictures}


def _shown(made: FilmSlice, unit: Unit, second: float) -> set[tuple[int, ...]]:
    """The colours of a group's pictures that cover some of the film's frame at this second.

    There are fewer colours than pictures in a large group, so two of them may share one.
    """
    frame = _frame(made, second)
    seen = [row.asset_id for row in unit.pictures if colour_share(frame, row.asset_id) >= 0.02]
    return _colours(seen)


def _span(made: FilmSlice, unit: Unit) -> tuple[float, float]:
    """The seconds of the film a group plays from and to; fails when it isn't in the film."""
    starts = made.starts_at(unit)
    drawing = json.loads((made.drawings / f"{unit.key}.json").read_text())
    return starts, starts + drawing["seconds"]


def _assert_plays(made: FilmSlice, unit: Unit) -> None:
    """The finished film shows the group: all its pictures together, after its photo alone (a
    wall) or before it (a mosaic). A spare picture only shows in the place of a lost one."""
    starts, ends = _span(made, unit)
    beat = (ends - starts) / unit.beats
    # What a picture's `enters` counts in, once the film gave the group its own length.
    squeezed = beat * unit.beats / unit.needs[0].comfortable
    settled = starts + (max(row.enters for row in unit.pictures) + 1.0) * squeezed
    leaves = ends if unit.leaves is None else starts + unit.leaves * squeezed
    planned = _colours(row.asset_id for row in unit.pictures if not row.options.get(SPARE))
    spares = [row.asset_id for row in unit.pictures if row.options.get(SPARE)]
    together = _shown(made, unit, (settled + leaves) / 2)
    assert together - planned <= _colours(spares)
    assert len(planned - together) <= len(spares)
    if len(_colours(row.asset_id for row in unit.pictures)) == len(unit.pictures):
        # A shadow on the background may look like the colour of a spare one.
        assert len(together) >= len(planned)
    alone = _full_screen(unit)
    if OPENS in alone:
        assert _shown(made, unit, starts + beat) == _colours([alone[OPENS]])
    if CLOSES in alone:
        assert _shown(made, unit, ends - beat) == _colours([alone[CLOSES]])


def _edited(made: FilmSlice, swaps: dict[str, str]) -> FilmSlice:
    """The saved film rendered again with these shots replaced, as its owner does."""
    revision = save_revision(Path(made.cut["__attempt_dir__"]), CutEdits(swaps=swaps))
    return replace(made, sound=(*made.sound, "--revision", str(revision.number))).again()


def _replaceable(made: FilmSlice, rows: Iterable[dict]) -> Iterator[tuple[str, str]]:
    """Photos of the film alone on their screen, each with another still of its moment."""
    for row in rows:
        if row["kind"] == "still" and len(row.get("slot") or [0]) == 1:
            others = [key for key in row["moment_alternatives"] or () if key in COLOURS]
            yield from [(row["asset_id"], other) for other in others]
