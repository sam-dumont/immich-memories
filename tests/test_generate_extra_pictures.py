"""A render asks again before it shows an extra picture, and goes on without the ones it can't."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from immich_memories import generate_dynamic
from immich_memories.analysis.dynamic.cut import CutShot, SettledCut
from immich_memories.analysis.dynamic.group_choice import Layout
from immich_memories.analysis.dynamic.many_pictures import group_unit
from immich_memories.analysis.dynamic.rules import LOOKS_BACK
from immich_memories.analysis.dynamic.saved import keep_dynamic_plan
from immich_memories.analysis.dynamic.step import DynamicStep
from immich_memories.analysis.dynamic.units import BEFORE, Need, Picture
from immich_memories.analysis.structure.group_material import (
    ExtraPicture,
    FacesInTime,
    GroupMaterial,
    PersonRun,
)
from immich_memories.api.immich import ImmichAPIError, ImmichNotFoundError
from immich_memories.cli.lost_shots import print_lost_shots
from immich_memories.db import open_store
from immich_memories.generate_dynamic import SourceMissing, with_dynamic_units
from immich_memories.generate_extra_pictures import picture_files
from immich_memories.generate_film_effects import DrawnEffects, FilmEffects, plan_of
from immich_memories.generate_lost_shots import what_a_film_lacks
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.group_grids import KINDS, MOSAIC, UPRIGHT, WIDE
from immich_memories.store import owner_decisions
from tests.test_dynamic_film import (  # noqa: F401
    Stills,
    _clips,
    _planned,
    _settings,
    _shots,
    _shown,
    cut,
    drawn_files_play,
    wall,
)
from tests.test_dynamic_fit import day
from tests.test_dynamic_plan import Maker
from tests.test_editorial_source_route import photo

pytestmark = pytest.mark.usefixtures("effects_on")

TAKEN = datetime(2024, 2, 8, 12, tzinfo=UTC)
OFFERED = ("one", "two", "three")


class Immich:
    """An Immich with these pictures; an error among them is what it answers."""

    def __init__(self, **changed) -> None:
        self.assets = {key: photo(key, at=TAKEN) for key in OFFERED} | changed
        self.downloads = []

    def get_asset(self, asset_id):
        answer = self.assets[asset_id]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def download_asset(self, asset_id, path, *, edited=False):
        self.downloads.append((asset_id, edited))
        Path(path).write_bytes(b"picture")
        return path


def changed(asset_id="two", **fields):
    return photo(asset_id, at=TAKEN).model_copy(update=fields)


@pytest.fixture
def film(cut):  # noqa: F811
    """A saved cut whose search let three extra pictures through and refused one."""
    params, attempt = cut
    # As the render has it, before anything is drawn.
    open_store(params.config)
    material = GroupMaterial(
        extras=tuple(
            ExtraPicture(key, TAKEN, "", 7, "chosen-6", "period", "", False, 1.0, "portrait")
            for key in OFFERED
        ),
        refused={"private room": ("secret",)},
    )
    plan = json.loads((attempt / "plan.private.json").read_text())
    plan["group_material"] = material.as_record()
    (attempt / "plan.private.json").write_text(json.dumps(plan))
    return replace(params, client=Immich())


def test_each_picture_comes_with_its_file_and_is_downloaded_once(film, tmp_path):
    film.client.assets["two"] = changed(is_edited=True)

    first = picture_files(film, ["one", "two", "one"], tmp_path)
    again = picture_files(film, ["two"], tmp_path)

    assert list(first) == ["one", "two"]
    assert all(row.path.read_bytes() == b"picture" for row in first.values())
    assert first["two"].asset.is_edited
    assert again["two"].path == first["two"].path
    assert film.client.downloads == [("one", False), ("two", True)]


@pytest.mark.parametrize(
    ("answer", "words"),
    [
        (ImmichNotFoundError("gone", status_code=404), "gone from Immich"),
        (changed(is_trashed=True), "in the trash"),
        (changed(visibility="archive"), "archived"),
        (changed(visibility="locked"), "locked"),
        (ImmichAPIError("down", status_code=500), "could not give them"),
    ],
)
def test_a_picture_that_changed_in_immich_since_is_left_out_alone(
    film, tmp_path, caplog, answer, words
):
    film.client.assets["two"] = answer

    assert list(picture_files(film, OFFERED, tmp_path)) == ["one", "three"]
    [line] = [row.message for row in caplog.records if row.levelno == logging.WARNING]
    assert words in line
    assert "two" not in line


def test_a_picture_whose_file_is_gone_is_left_out_alone(film, tmp_path, monkeypatch, caplog):
    """Immich still lists it, and has lost its file: only the download says so."""
    download = film.client.download_asset

    def gone(asset_id, path, *, edited=False):
        if asset_id == "two":
            raise ImmichNotFoundError("gone", status_code=404)
        return download(asset_id, path, edited=edited)

    monkeypatch.setattr(film.client, "download_asset", gone)

    assert list(picture_files(film, OFFERED, tmp_path)) == ["one", "three"]
    assert "could not give them" in caplog.text


def test_a_picture_the_owner_ruled_out_since_is_not_even_asked_for(film, tmp_path):
    owner_decisions.decide(open_store(film.config), "two", owner_decisions.NEVER_USE, via="cli")

    assert list(picture_files(film, OFFERED, tmp_path)) == ["one", "three"]
    assert [key for key, _ in film.client.downloads] == ["one", "three"]


def test_only_what_the_film_s_own_checks_let_through_is_given(film, tmp_path):
    film.client.assets["secret"] = changed("secret")
    film.client.assets["another"] = changed("another")

    assert picture_files(film, ["secret", "another"], tmp_path) == {}
    assert film.client.downloads == []


def test_a_run_shows_the_pictures_a_wall_may_not_repeat(film, tmp_path):
    """The faces of a year, or one person on other days, may look like a photo of the film."""
    path = film.editorial_attempt_dir / "plan.private.json"
    plan = json.loads(path.read_text())
    offered = GroupMaterial.from_record(plan["group_material"])
    face, posed = (replace(offered.extras[0], asset_id=key) for key in ("face", "posed"))
    material = replace(
        offered,
        refused={"repeat": ("face", "posed", "alike")},
        person_runs=(PersonRun((posed,), ((0.1, 0.1, 0.5, 0.9),)),),
        faces=FacesInTime((face,), "chosen-6", {}),
    )
    path.write_text(json.dumps(plan | {"group_material": material.as_record()}))
    film.client.assets |= {key: changed(key) for key in ("face", "posed", "alike")}

    assert list(picture_files(film, ["face", "posed", "alike"], tmp_path)) == ["face", "posed"]


def test_a_themed_moment_gets_the_pictures_only_it_may_show(film, tmp_path):
    """The same beach on another day: too like a photo of the film for any other group."""
    path = film.editorial_attempt_dir / "plan.private.json"
    plan = json.loads(path.read_text())
    offered = GroupMaterial.from_record(plan["group_material"])
    material = replace(offered, of_themes=(replace(offered.extras[0], asset_id="again"),))
    path.write_text(json.dumps(plan | {"group_material": material.as_record()}))
    film.client.assets["again"] = changed("again")

    assert list(picture_files(film, ["one", "again"], tmp_path)) == ["one", "again"]


def test_without_a_connection_or_a_readable_cut_there_is_no_extra_picture(film, tmp_path):
    assert picture_files(replace(film, client=None), OFFERED, tmp_path) == {}
    assert picture_files(replace(film, editorial_attempt_dir=None), OFFERED, tmp_path) == {}
    (film.editorial_attempt_dir / "plan.private.json").write_text("{")
    assert picture_files(film, OFFERED, tmp_path) == {}


# --- in a group ----------------------------------------------------------------------------


@pytest.fixture
def drawn(monkeypatch):
    """What the drawer of walls was asked to draw, and the files it had for it."""
    seen = []

    def draw(asked, clips, studio):
        seen.append((asked.unit, {key: row.path.name for key, row in studio.pictures.items()}))
        return replace(clips[0], path=Path("wall.mp4"), duration=asked.seconds)

    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {"wall": draw})
    return seen


def _group(film, *needs):
    """Keep a plan with one wall of two shots and the three extra pictures."""
    attempt = film.editorial_attempt_dir
    found = json.loads((attempt / "plan.private.json").read_text())["group_material"]
    shots = tuple(
        CutShot(key, end - start, taken_at=day(n))
        for n, (key, (start, end)) in enumerate(film.clip_segments.items())
    )
    settled = SettledCut(shots, 5.0)
    made = replace(wall(6, 7, extra=OFFERED), needs=tuple(Need(*need) for need in needs))
    step = DynamicStep(7, (Maker(made),), GroupMaterial.from_record(found))
    plan = keep_dynamic_plan(lambda: step, lambda: settled, attempt)
    assert plan.units


def test_a_drawer_gets_the_files_of_its_extra_pictures(film, drawn):
    _group(film, (5, 16, 22))

    _shown(film)

    [(unit, files)] = drawn
    assert unit.extra == OFFERED
    assert files.keys() == set(OFFERED)


def test_a_group_that_loses_a_picture_is_drawn_with_the_others(film, drawn):
    _group(film, (5, 16, 22), (4, 12, 18))
    film.client.assets["two"] = changed(is_trashed=True)

    clips, made, _ = _shown(film)

    [(unit, _)] = drawn
    assert unit.extra == ("one", "three")
    [one] = [clip for clip in made if clip.cells]
    assert one.duration == pytest.approx(18 * 0.6)
    assert _shots(made) == _shots(clips)


def test_a_group_with_no_layout_for_what_is_left_plays_its_shots(film, drawn):
    _group(film, (5, 16, 22))
    film.client.assets["two"] = changed(is_trashed=True)

    clips, made, extra = _shown(film)

    assert not drawn
    assert _shots(made) == _shots(clips)
    # The photos take the group's time over: the film lasts as long as its song expects.
    assert extra > 0
    assert not [clip for clip in made if clip.cells]


def _mosaic_of(film, count: int, monkeypatch):
    """A film whose one group is a mosaic of so many extra pictures, on a wide screen."""
    keys = [f"extra-{n}" for n in range(count)]
    offered = tuple(
        ExtraPicture(
            key, day(8.5 + n / 100), "", 9, "chosen-9", "period", "", False, 1.0, "portrait"
        )
        for n, key in enumerate(keys)
    )
    client = Immich(
        **{key: photo(key, at=row.taken) for key, row in zip(keys, offered, strict=True)}
    )
    look = {"seed": 3, "way": 1, "lean": 0.3}
    layout = Layout(MOSAIC, WIDE, UPRIGHT)
    main = Picture(keys[-1], "extra", taken_at=offered[-1].taken.isoformat())
    unit = group_unit(MOSAIC, main, offered[:-1], look, layout=layout)
    unit = replace(unit, at=BEFORE, anchor="chosen-9", options=unit.options | {LOOKS_BACK: True})
    plan_file = film.editorial_attempt_dir / "plan.private.json"
    plan = json.loads(plan_file.read_text())
    plan["group_material"] = GroupMaterial(extras=offered).as_record()
    plan_file.write_text(json.dumps(plan))
    _planned(film, Maker(unit), allowed=70.0)
    monkeypatch.setattr(generate_dynamic, "_canvas", lambda _params: (1920, 1080))
    return replace(film, client=client), keys


@pytest.fixture
def groups_drawn(monkeypatch):
    """Every group that was drawn: its kind and its pictures, and those that can't be read."""
    drawn, unreadable = [], set()

    def draws(asked, _clips, _studio):
        if bad := unreadable & set(asked.unit.extra):
            raise SourceMissing(*bad, why="can't be read")
        drawn.append((asked.unit.effect, set(asked.unit.extra)))
        return AssemblyClip(Path("group.mp4"), asked.seconds, is_photo=True)

    monkeypatch.setattr(generate_dynamic, "_DRAWERS", dict.fromkeys(KINDS, draws))
    return drawn, unreadable


@pytest.mark.parametrize("how", ["gone from Immich", "not to be read"])
def test_a_group_too_small_after_a_loss_is_another_group_of_the_others(
    film, monkeypatch, groups_drawn, caplog, how
):
    film, keys = _mosaic_of(film, 8, monkeypatch)
    drawn, unreadable = groups_drawn
    if how == "gone from Immich":
        film.client.assets[keys[2]] = ImmichNotFoundError("gone", status_code=404)
    else:
        unreadable.add(keys[2])

    _, made, _ = _shown(film)

    [(kind, shown)] = drawn
    assert kind != MOSAIC
    assert len(shown) >= 5
    assert shown <= {*keys} - {keys[2]}
    assert "group.mp4" in {clip.path.name for clip in made}
    assert "left out:" not in caplog.text


def test_what_a_film_went_without_is_in_its_record_with_the_true_reason(
    film, monkeypatch, groups_drawn, capsys
):
    film, keys = _mosaic_of(film, 8, monkeypatch)
    groups_drawn[1].update(keys[:6])
    settings = _settings()

    with_dynamic_units(film, _clips(film), settings, film.editorial_attempt_dir / "run", Stills())

    [said] = [row for row in settings.drawn_effects.left_out if row.startswith("warn.")]
    assert what_a_film_lacks(["something else", said]) == [said]
    print_lost_shots([said])
    printed = " ".join(capsys.readouterr().out.split())
    assert "mosaic effect is left out: One of its pictures can't be read" in printed


def test_a_render_worker_plays_what_it_was_sent_or_less(film, monkeypatch, groups_drawn):
    """The app that sent the plan reads what came of it by its place there: no new group."""
    film, keys = _mosaic_of(film, 8, monkeypatch)
    groups_drawn[1].add(keys[2])
    sent = FilmEffects(plan_of(film), pictures=frozenset(keys))
    settings = _settings()

    made, _ = with_dynamic_units(
        replace(film, film_effects=sent),
        _clips(film),
        settings,
        film.editorial_attempt_dir / "run",
        Stills(),
    )

    assert groups_drawn[0] == []
    assert _shots(made) == [*film.clip_segments]
    told = settings.drawn_effects.record(sent.plan)
    assert DrawnEffects.told(told, sent.plan, ()).left_out
