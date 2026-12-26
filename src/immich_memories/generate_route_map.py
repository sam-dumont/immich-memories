"""Draws a route map of the dynamic plan: the day's geometry and pictures, put into a scene.

The plan names the day and the look, never a place. The line is read again from the kept track
files, so a recording the owner deleted since is on no later render either.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from immich_memories.analysis.dynamic.route_maps import ROUTE_MAP, is_journey
from immich_memories.generate_photos import detect_photo_resolution
from immich_memories.i18n import resolve_film_locale
from immich_memories.photos.animator import upright_srgb
from immich_memories.photos.photo_pipeline import download_photo, source_photo_path
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.encoding_plan import intermediate_encoding_plan
from immich_memories.processing.ffmpeg_prober import FILM_WITHOUT_VIDEO_FPS
from immich_memories.route_map.colours import nearest_to, of_a_journey
from immich_memories.route_map.course import Course, Plane
from immich_memories.route_map.ink import Pixels
from immich_memories.route_map.motion import Moments
from immich_memories.route_map.render import only_paper, render_route_map
from immich_memories.route_map.scene import Look, Scene, Stop
from immich_memories.route_map.wording import words_for
from immich_memories.tracks.figures import figures_of, together
from immich_memories.tracks.library import track_library
from immich_memories.tracks.line import Line
from immich_memories.tracks.routes import FilmRoutes, RouteDay
from immich_memories.tracks.saved_routes import load_film_routes

if TYPE_CHECKING:
    from immich_memories.analysis.dynamic.units import Unit
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_dynamic import Studio, UnitToDraw

# Longest side a picture is kept at: a card is never larger than about half a 4K frame.
_PICTURE_PX = 1600


def draw_route_map(
    asked: UnitToDraw, clips: Sequence[AssemblyClip], studio: Studio
) -> AssemblyClip:
    """The route's one clip. Raises when it can't be drawn: its photos then play as shots."""
    params = studio.params
    if params.privacy_mode or params.editorial_attempt_dir is None:
        raise ValueError("This film may not show where anybody was")
    routes = load_film_routes(params.editorial_attempt_dir, track_library())
    scene = _scene(asked, routes, _pictures(asked.unit, clips, studio), studio)
    width, height = detect_photo_resolution(params)
    plan = intermediate_encoding_plan(studio.settings.encoding_plan)
    # The tilted map was planned for a machine with more power, or asked for.
    light = asked.unit.effect == ROUTE_MAP and only_paper(plan, width, height)
    output = studio.directory / f"{asked.unit.key}-route-{round(asked.seconds * 1000)}.mp4"
    render_route_map(
        scene,
        output,
        width=width,
        height=height,
        fps=params.photo_fps or FILM_WITHOUT_VIDEO_FPS,
        plan=plan,
        tiles=params.config.network.map_tiles and not light,
    )
    return AssemblyClip(path=output, duration=asked.seconds, asset_id=asked.unit.key)


def _scene(
    asked: UnitToDraw, routes: FilmRoutes, pictures: Mapping[str, Pixels], studio: Studio
) -> Scene:
    options = asked.unit.options
    place = {day.day.isoformat(): number for number, day in enumerate(routes.days)}[options["day"]]
    day = routes.days[place]
    first = options["colour"]
    journey = routes.days if is_journey(routes) else ()
    on_route = {picture.asset_id: picture for picture in (*day.pictures, *day.others)}
    figures = figures_of(_lines(day), day.sport)
    closes = bool(options["closes"])
    total = together(figures_of(_lines(each), each.sport) for each in journey) if closes else None
    enters = [at for at in asked.enters if at is not None]
    course = Course.of(_lines(day), Plane.around(_lines(day)))
    stops = [
        Stop(pictures[row.asset_id], course.metres_at(on_route[row.asset_id].at))
        for row in asked.unit.pictures
    ]
    return Scene.of(
        _lines(day),
        stops,
        Moments.of(enters, asked.leaves or asked.seconds, asked.seconds),
        look=Look(options["look"]),
        colour=of_a_journey(first, place) if journey else nearest_to([*pictures.values()], first),
        words=words_for(
            day.day,
            figures,
            resolve_film_locale(studio.params.config.title_screens.locale),
            journey=[each.day for each in journey],
            total=total,
        ),
        figures=figures,
        total=total,
        others=[
            (_lines(other), of_a_journey(first, number), number < place)
            for number, other in enumerate(journey)
            if number != place
        ],
        whole=closes,
    )


def _lines(day: RouteDay) -> list[Line]:
    return [piece.line for piece in day.pieces]


def _pictures(unit: Unit, clips: Sequence[AssemblyClip], studio: Studio) -> dict[str, Pixels]:
    """Every picture of the unit, upright. An extra one that can't be had is told apart: the
    map is then asked for again without it."""
    from immich_memories.generate_dynamic import SourceMissing

    if missing := [key for key in unit.extra if key not in studio.pictures]:
        raise SourceMissing(*missing)
    shots = {shot.asset_id: shot for clip in clips for shot in (clip.cells or (clip,))}
    return {
        row.asset_id: _decoded(
            studio.pictures[row.asset_id].path
            if row.asset_id in unit.extra
            else _file_of(shots[row.asset_id], studio.params)
        )
        for row in unit.pictures
    }


def _file_of(shot: AssemblyClip, params: GenerationParams) -> Path:
    """The photo a shot was drawn from: still beside it, or asked for again."""
    beside = (path for path in shot.path.parent.glob(f"{shot.asset_id}.*") if path.is_file())
    if (path := next(beside, None)) is not None:
        return path
    if params.client is None:
        raise ValueError("A photo of a route map is gone, and there is no Immich to ask")
    asset = params.client.get_asset(shot.asset_id)
    path = source_photo_path(asset, shot.path.parent)
    download_photo(params.client.download_asset, asset, path)
    return path


def _decoded(path: Path) -> Pixels:
    return np.asarray(upright_srgb(path, _PICTURE_PX))
