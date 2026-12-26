"""A route map as the render asks for it: a clip of the film, or nothing at all."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PIL import Image

from immich_memories import generate_route_map
from immich_memories.analysis.dynamic.route_maps import RouteMaps
from immich_memories.config.loader import Config
from immich_memories.generate_dynamic import SourceMissing, Studio, UnitToDraw
from immich_memories.generate_route_map import draw_route_map
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.drawn_file import check_plays
from immich_memories.processing.encoding_plan import (
    EncodingRequest,
    HdrTransfer,
    lossless_encoding_plan,
    resolve_encoding_plan,
)
from immich_memories.processing.hardware import HWAccelCapabilities
from immich_memories.route_map import render
from immich_memories.route_map.layout import Layout
from immich_memories.route_map.render import render_route_map
from immich_memories.route_map.scene import Look
from immich_memories.route_map.views import Journey
from immich_memories.titles.encoding import title_color_filter
from immich_memories.tracks.routes import FilmRoutes, Role
from tests.route_map.scenes import scene
from tests.route_map.test_route_maps import extra, film, on_way, route_day, shot

GREEN, MAGENTA = (30, 200, 60), (210, 30, 170)
SIZE = (270, 480)


@pytest.fixture
def drawing(tmp_path, monkeypatch):
    """A film's unit with a photo of the cut and an extra picture, and all a drawer is given."""
    day = route_day([on_way("chosen", 0.25)], [on_way("extra", 0.7)])
    routes = FilmRoutes(Role.SINGLE_OUTING, (day,))
    cut = film(shot("chosen", 0.25), extras=[extra("extra")])
    [unit, *_] = RouteMaps(routes).units(cut)
    unit = replace(unit, options={**unit.options, "look": str(Look.PAPER)})
    # WHY: the kept files are read in their own tests; this one is about drawing them.
    monkeypatch.setattr(generate_route_map, "load_film_routes", lambda *_: routes)
    monkeypatch.setattr(generate_route_map, "detect_photo_resolution", lambda _: SIZE)
    for name, colour in (("chosen", GREEN), ("extra", MAGENTA)):
        Image.new("RGB", (640, 480), colour).save(tmp_path / f"{name}.jpg", quality=95)
    params = SimpleNamespace(
        config=Config(),
        privacy_mode=False,
        editorial_attempt_dir=tmp_path,
        photo_fps=10,
        client=None,
    )
    pictures = {"extra": SimpleNamespace(path=tmp_path / "extra.jpg")}
    settings = SimpleNamespace(encoding_plan=standalone_assembly_encoding_plan())
    studio = Studio(params, settings, tmp_path, pictures)
    enters = tuple(row.enters * 0.6 for row in unit.pictures)
    asked = UnitToDraw(unit, unit.needs[0].comfortable * 0.6, enters, unit.leaves * 0.6)
    clip = AssemblyClip(tmp_path / "chosen_photo.mp4", 4.0, asset_id="chosen", is_photo=True)
    return asked, [clip], studio


def _frame(path, seconds):
    film = cv2.VideoCapture(str(path))
    film.set(cv2.CAP_PROP_POS_MSEC, seconds * 1000)
    read, frame = film.read()
    film.release()
    assert read
    return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB).astype(int)


def _share(frame, colour):
    return float((np.abs(frame - np.array(colour)).max(axis=2) < 40).mean())


def test_the_map_lasts_as_asked_and_shows_each_picture_at_its_moment(drawing):
    asked, clips, studio = drawing
    drawn = draw_route_map(asked, clips, studio)

    assert drawn.duration == asked.seconds
    check_plays(drawn.path, drawn.duration)
    first, second = (at + 1.5 for at in asked.enters)
    start = _frame(drawn.path, 0)
    assert start.shape[:2] == (SIZE[1], SIZE[0])
    assert max(_share(start, GREEN), _share(start, MAGENTA)) < 0.001
    assert start.mean() > 100  # no dark ground
    assert (
        _share(_frame(drawn.path, first), GREEN) > 0.1 > _share(_frame(drawn.path, second), GREEN)
    )
    assert _share(_frame(drawn.path, second), MAGENTA) > 0.1


def test_a_missing_extra_picture_is_named_so_the_map_is_asked_for_without_it(drawing):
    asked, clips, studio = drawing
    with pytest.raises(SourceMissing) as missing:
        draw_route_map(asked, clips, replace(studio, pictures={}))
    assert missing.value.asset_ids == {"extra"}


@pytest.mark.feature("tracks.route-map")
def test_a_film_in_privacy_mode_draws_no_route(drawing):
    asked, clips, studio = drawing
    studio.params.privacy_mode = True
    with pytest.raises(ValueError):
        draw_route_map(asked, clips, studio)
    assert not list(studio.directory.glob("*route*"))


@pytest.mark.parametrize(
    ("size", "effect", "encoder", "colours", "satellite"),
    [
        ((1920, 1080), "route-map", "libx264", HdrTransfer.NONE, True),
        ((1920, 1080), "route-map", "libx264", HdrTransfer.HLG, False),
        ((3840, 2160), "route-map", "libx264", HdrTransfer.NONE, False),
        ((3840, 2160), "route-map", "hevc_videotoolbox", HdrTransfer.HLG, True),
        ((3840, 2160), "route-map-tilted", "libx264", HdrTransfer.HLG, True),
    ],
)
def test_processors_alone_draw_a_4k_or_hdr_route_on_paper(
    drawing, monkeypatch, size, effect, encoder, colours, satellite
):
    asked, clips, studio = drawing
    studio.params.config.network.map_tiles = True
    plan = replace(studio.settings.encoding_plan, encoder=encoder, target_transfer=colours)
    studio = replace(studio, settings=SimpleNamespace(encoding_plan=plan))
    told = {}
    monkeypatch.setattr(generate_route_map, "detect_photo_resolution", lambda _: size)
    # WHY: whether satellite pictures may be asked for is the question, not drawing 4K.
    monkeypatch.setattr(
        generate_route_map, "render_route_map", lambda *_, **with_: told.update(with_)
    )

    draw_route_map(replace(asked, unit=replace(asked.unit, effect=effect)), clips, studio)

    assert told["tiles"] is satellite


def test_a_deleted_recording_is_on_no_later_render(drawing, monkeypatch):
    asked, clips, studio = drawing
    monkeypatch.setattr(generate_route_map, "load_film_routes", lambda *_: FilmRoutes())
    with pytest.raises(LookupError):
        draw_route_map(asked, clips, studio)


def test_an_hdr_map_keeps_every_frame_though_only_new_ones_are_converted(tmp_path, monkeypatch):
    wanted = scene()
    request = EncodingRequest("h265", "auto", False, "fast", 23, "mp4")
    film = resolve_encoding_plan(request, HWAccelCapabilities(), input_transfer=HdrTransfer.HLG)
    plan = lossless_encoding_plan(film)
    size = {"width": 270, "height": 480, "fps": 10, "plan": plan, "tiles": False}

    thrifty = render_route_map(wanted, tmp_path / "thrifty.mp4", **size)
    monkeypatch.setattr(render, "_colours", lambda plan, _: title_color_filter(plan))
    every = render_route_map(wanted, tmp_path / "every.mp4", **size)

    first, second = _raw(thrifty), _raw(every)
    assert len(first) == len(second) == 10 * wanted.moments.seconds
    assert np.array_equal(first, second)


def _raw(path):
    frames = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v", "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(frames, np.uint16).reshape(-1, 480 * 270 * 3 // 2)


def test_the_marker_is_at_each_photo_while_it_stands(drawing, monkeypatch):
    shown = []
    monkeypatch.setattr(
        generate_route_map, "render_route_map", lambda scene, *_, **__: shown.append(scene)
    )
    asked, clips, studio = drawing

    draw_route_map(asked, clips, studio)

    [made] = shown
    journey = Journey.of(made, Layout.of(480, 270, made.look), 30)
    assert made.stops[0].metres > 1000
    for stop, enters in zip(made.stops, asked.enters, strict=True):
        assert journey.travelled[round(enters * 30) + 5] == pytest.approx(stop.metres, abs=5)
