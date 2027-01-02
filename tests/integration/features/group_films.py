"""What the film tests of groups share: how a film is steered, and how one is looked at."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

import numpy as np

from immich_memories.analysis.dynamic.group_places import SPARE
from immich_memories.analysis.dynamic.group_times import BOTH, CLOSES, OPENS, SHOWN
from immich_memories.analysis.dynamic.units import Unit
from immich_memories.operations.cut_revisions import CutEdits, save_revision
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from tests.e2e.fake_library import HELD_PICTURES, LIBRARY
from tests.integration.features.film_slice import (
    COLOURS,
    FilmSlice,
    colour_share,
)

# WHY: other group makers have their own films and can take this group's photo or time.
_WITHOUT_OTHER_GROUPS = """
from immich_memories.analysis.dynamic import step
_other_groups = (
    step.split_pair, step.closing_collage, step.day_run, step.comes_back, step.close_shots,
)
step._MAKERS = tuple(make for make in step._MAKERS if make not in _other_groups)
"""

# WHY: the seed draws which kind a film gets; a film of each is wanted, whatever the library is.
_ONLY = (
    _WITHOUT_OTHER_GROUPS
    + """
from immich_memories.analysis.dynamic import many_pictures
many_pictures._turns = lambda seed, **_: [[({kind!r},)], [({kind!r},)]]
"""
)


# WHY: these want an upright photo of the film's own on an upright screen. The library's days with
# many pictures only gave this film wide ones, and pictures of different days don't fill a group.
_UPRIGHT = """
from immich_memories.analysis.structure import extra_pictures, group_material
group_material.shape_of = extra_pictures.shape_of = lambda _asset: "portrait"
"""


_WANT_UPRIGHT = {"wall", "carousel", "quick_stills"}


_FILM = (
    "--memory-type", "year_in_review", "--year", LIBRARY[0].taken_at[:4],
    "--duration", "60", "--include-photos",
)  # fmt: skip


_PROCESSOR_ONLY = {"IMMICH_FORCE_CPU": "1"}


Film = Callable[..., FilmSlice]


# Each kind that can come up in a film, with the fewest pictures beside its photo.
_BESIDE = {
    "wall": 11,
    "mosaic": 8,
    "cloud": 6,
    "carousel": 4,
    "large_and_small": 3,
    "quick_stills": 3,
    "inset_run": 2,
}


# The kinds `test_groups_in_a_film.py` films; `test_more_groups_in_a_film.py` films the others that
# aren't in `_OVER_THE_SCREEN`.
_FILMED_FIRST = ("wall", "mosaic")
_IN_TURN = {"carousel", "quick_stills", "inset_run"}
# The film of this kind is half as long again as the others.
_IN_LONG_FILMS = {"cloud"}
# The upright HDR films that share a file with the long ones, so that no file takes too long.
_BESIDE_LONG_FILMS = _IN_LONG_FILMS | {"large_and_small"}
# These fill the screen, or show over a photo that does. They have files of their own:
# `test_stills_and_insets_in_a_film.py`, and the same in PQ and in HLG. A square film has none of them:
# no picture has its shape, which quick stills need, and an inset run has no room beside faces there.
_OVER_THE_SCREEN = {"quick_stills", "inset_run"}
# These have their own film tests.
_IN_FILMS_OF_THEIR_OWN = {
    "one_person",
    "face_run",
    ROUTE_TILTED,
    ROUTE_ABOVE,
    "speed-ramp",
    "chain",
    "live_hold",
    "parallax",
    "burst",
    "stack",
    "inset_burst",
    "split",
}


# The library's one long journey, by the names of its pictures.
_ON_THE_JOURNEY = ("north", "trip-")


# The film's own dissolve into a group and out of it, which mixes two pictures into colours that
# may be another one's: nothing is read while it lasts.
_DISSOLVE = 1.0


def _film_with(kind: str) -> tuple[str, ...]:
    """A film long enough for a group of this kind: a cloud takes nine seconds, which a film of
    one minute has no room for."""
    return (*_FILM, "--duration", "90") if kind == "cloud" else _FILM


def _group_level(kind: str, orientation: str) -> dict[str, str]:
    """The drawing tests need the group even where Auto omits it on a small CPU."""
    if kind == "inset_run" or (kind == "carousel" and orientation == "square"):
        return {"IMMICH_MEMORIES_EFFECTS__LEVEL": "medium"}
    return {}


def _only(kind: str, orientation: str = "portrait") -> str:
    upright = orientation == "portrait" and kind in _WANT_UPRIGHT
    return _ONLY.format(kind=kind) + (_UPRIGHT if upright else "")


def _groups(made: FilmSlice) -> list[Unit]:
    groups = [unit for unit in made.plan.units if unit.kind == "group"]
    assert groups, made.result.explain()
    return groups


def _full_screen(unit: Unit) -> dict[str, str]:
    """The photos of the film the group opens on and ends on."""
    alone = {row.options[SHOWN]: row.asset_id for row in unit.pictures if SHOWN in row.options}
    return dict.fromkeys((OPENS, CLOSES), alone[BOTH]) if BOTH in alone else alone


def _assert_photos_play(made: FilmSlice, photos: set[str]) -> None:
    looks = [_frame(made, second) for second in np.arange(0, _length(made), 0.5)]
    for key in photos:
        assert any(colour_share(look, key) > 0.3 for look in looks), key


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
    """The finished film shows the group: all its pictures, together or in turn, and its photo
    alone before or after them. A spare picture only shows in the place of a lost one."""
    starts, ends = _span(made, unit)
    beat = (ends - starts) / unit.beats
    # What a picture's `enters` counts in, once the film gave the group its own length.
    squeezed = beat * unit.beats / unit.needs[0].comfortable
    settled = starts + (max(row.enters for row in unit.pictures) + 1.0) * squeezed
    leaves = ends if unit.leaves is None else starts + unit.leaves * squeezed
    planned = _colours(row.asset_id for row in unit.pictures if not row.options.get(SPARE))
    spares = [row.asset_id for row in unit.pictures if row.options.get(SPARE)]
    if unit.effect in _IN_TURN:
        seconds = np.arange(starts + _DISSOLVE, ends - _DISSOLVE, beat / 2)
        looks = [_shown(made, unit, second) for second in seconds]
        # Halfway a turn the pictures mix into other colours for an instant; one that is really
        # there stays for a beat at least.
        stay = set().union(*(one & two for one, two in pairwise(looks)))
        together = set().union(*looks) & planned | stay
    else:
        together = _shown(made, unit, (settled + leaves) / 2)
    assert together - planned <= _colours(spares)
    assert len(planned - together) <= len(spares)
    if len(_colours(row.asset_id for row in unit.pictures)) == len(unit.pictures):
        # A shadow on the background may look like the colour of a spare one.
        assert len(together) >= len(planned)
    alone = _full_screen(unit)
    if OPENS in alone:
        # The large print starts drawing back before beat two. At a second the exposed
        # background can already have a spare picture's colour. Beat one is past the fade.
        opening = beat if unit.effect == "large_and_small" else _DISSOLVE
        assert _shown(made, unit, starts + opening) == _colours([alone[OPENS]])
    if CLOSES in alone:
        assert _shown(made, unit, ends - _DISSOLVE) == _colours([alone[CLOSES]])


def _assert_shows_groups(film: Film, kind: str, orientation: str) -> None:
    """Each of the film's groups is of this kind, large enough, and plays."""
    made = film(kind, orientation)

    for unit in _groups(made):
        assert unit.effect == kind
        assert len(unit.extra) >= _BESIDE[kind]
        _assert_plays(made, unit)


def _have_one_thing_in_common(asset_ids: Iterable[str]) -> bool:
    """Whether these are of one person or town, of one journey, or of one outing: a day on which
    nobody put the camera away for three hours between the first of them and the last. By the
    library's own facts, not by what the app made of them."""
    library = {picture.asset_id: picture for picture in LIBRARY}
    group = [library[asset_id] for asset_id in asset_ids]
    if set.intersection(*(set(picture.people) for picture in group)):
        return True
    if len({picture.place.city if picture.place else picture.asset_id for picture in group}) == 1:
        return True
    if all(picture.set_key.startswith(_ON_THE_JOURNEY) for picture in group):
        return True
    first, last = min(p.local_at for p in group), max(p.local_at for p in group)
    out = sorted(p.local_at for p in LIBRARY if first <= p.local_at <= last)
    hours = [datetime.fromisoformat(at) for at in out]
    return first[:10] == last[:10] and all(b - a <= timedelta(hours=3) for a, b in pairwise(hours))


def _assert_belong_together(film: Film, kind: str, orientation: str) -> None:
    """Nobody tells this film what it is about. Its groups have a subject all the same: pictures
    that only have their days in common are none."""
    made = film(kind, orientation)
    private = {picture.asset_id for picture in HELD_PICTURES}
    assert private.isdisjoint(row["asset_id"] for row in made.cut["carriers"])
    assert private.isdisjoint(row["asset_id"] for row in made.cut["group_material"]["extras"])
    for unit in _groups(made):
        assert _have_one_thing_in_common(row.asset_id for row in unit.pictures), unit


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


def _in_sight(made: FilmSlice, asset_id: str, start: float, end: float) -> bool:
    """Whether the film shows this still between two of its seconds."""
    return any(
        colour_share(_frame(made, second), asset_id) >= 0.05
        for second in np.arange(max(0.0, start), end, 0.5)
    )


def _assert_plays_between_its_shots(film: Film, kind: str, orientation: str) -> None:
    made = film(kind, orientation)
    shots = [row["asset_id"] for row in made.cut["carriers"]]
    for unit in _groups(made):
        at = [shots.index(key) for key in unit.chosen]
        starts, ends = _span(made, unit)
        # The nearest stills around it: a video keeps its own pictures and can't be recognised.
        before = [key for key in shots[: min(at)] if key in COLOURS][-1:]
        after = [key for key in shots[max(at) + 1 :] if key in COLOURS][:1]
        assert before or after
        for key in before:
            assert _in_sight(made, key, starts - 15, starts + 1), key
        for key in after:
            assert _in_sight(made, key, ends - 1, ends + 15), key


def assert_groups_are_made_of_live_photos_that_play(made: FilmSlice) -> None:
    """The film plays its photos, and every group of it takes some of those."""
    kinds = {row["asset_id"]: row["kind"] for row in made.cut["carriers"]}
    assert "still" not in kinds.values()
    for unit in _groups(made):
        assert {kinds[key] for key in unit.chosen} == {"live-motion"}
