"""Draws a route map of the dynamic plan, and tells the film how the shots beside it join it.

The plan names a day and moments of it, never a place, and what is worth telling between them. The
way is read again from the kept track files, so a recording the owner deleted since is on no later
render either. A map needs its real ground: when that can't be had, the film goes without.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import numpy as np

from immich_memories.generate_photos import detect_photo_resolution
from immich_memories.i18n import resolve_film_locale
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.drawn_file import CannotDraw
from immich_memories.processing.drawn_joins import LANDING, TAKE_OFF, DrawnJoin
from immich_memories.processing.encoding_plan import intermediate_encoding_plan
from immich_memories.processing.ffmpeg_prober import FILM_WITHOUT_VIDEO_FPS
from immich_memories.route_map.country import (
    MakeRide,
    ground_for_all,
    mapped_country,
)
from immich_memories.route_map.course import Course
from immich_memories.route_map.facts import ground_folder, town_of
from immich_memories.route_map.journey import HeightAt, Moment, Ride
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from immich_memories.route_map.pace import ALL_OF_IT_SECONDS, TRAVEL_SECONDS
from immich_memories.route_map.painter import Painter, Place, Said
from immich_memories.route_map.plane import Plane
from immich_memories.route_map.render import render_route
from immich_memories.route_map.roads import CREDIT as ROADS_CREDIT
from immich_memories.route_map.terrain import Style
from immich_memories.route_map.totals import surface_of, told_on_the_way, totals_of
from immich_memories.titles.map_look import BLUE
from immich_memories.titles.trip_stops import map_name
from immich_memories.tracks.library import track_library
from immich_memories.tracks.pictures import is_placed
from immich_memories.tracks.routes import RouteDay
from immich_memories.tracks.saved_routes import load_film_routes

if TYPE_CHECKING:
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_dynamic import Studio, UnitToDraw

__all__ = ["draw_route_map", "with_ground_for_all"]

logger = logging.getLogger(__name__)


def draw_route_map(
    asked: UnitToDraw, _clips: Sequence[AssemblyClip], studio: Studio
) -> AssemblyClip:
    """The map's own clip. Raises when it can't be drawn: the two shots then cut plainly."""
    params, unit = studio.params, asked.unit
    if params.privacy_mode:
        raise ValueError("This film may not show where anybody was")
    day = _day_of(params, unit.options["day"])
    output = studio.directory / f"{unit.key}-{round(asked.seconds * 1000)}.mp4"
    plan = intermediate_encoding_plan(studio.settings.encoding_plan)

    painter = _painter(day, asked, params, studio.names)
    if asked.sketch:
        painter.ride = painter.ride.standing()
    render_route(painter, output, plan, held=asked.sketch)
    _, after = unit.beside
    landing, opening = unit.options["leans"]
    fps = painter.ride.fps
    return AssemblyClip(
        path=output,
        duration=len(painter) / fps,
        sketch=asked.sketch,
        asset_id=unit.key,
        # WHY none on the whole route: the marker starts where the day did, and the shot before
        # wasn't taken there. It comes to the map as the film's other shots do.
        entered_by=None
        if unit.options["whole"]
        else DrawnJoin(
            LANDING, unit.key, {"spots": painter.landing_spots(), "fps": fps, "tilt": landing}
        ),
        drawn_join=None
        if after is None
        else DrawnJoin(
            TAKE_OFF,
            after,
            {"spots": painter.opening_spots(), "fps": fps, "tilt": opening},
        ),
    )


def with_ground_for_all(asked: Sequence[UnitToDraw], studio: Studio) -> Studio:
    """The studio to draw these units in: when the real ground of one of their maps can't be had,
    one that draws none of them."""
    params = studio.params
    maps = [each for each in asked if each.unit.effect in {ROUTE_TILTED, ROUTE_ABOVE}]
    if not maps or params.privacy_mode or not params.config.network.map_tiles:
        return studio
    journeys = []
    for each in maps:
        # One that has no way to show is left out when it is drawn, and says why.
        with suppress(Exception):
            journeys.append(_journey(_day_of(params, each.unit.options["day"]), each, params))
    if not journeys or ground_for_all(journeys, ground_folder(params.config), BLUE):
        return studio
    return replace(studio, params=_asking_nobody(params))


def _asking_nobody(params: GenerationParams) -> GenerationParams:
    """The same film without other people's maps."""
    network = params.config.network.model_copy(update={"map_tiles": False})
    return replace(params, config=params.config.model_copy(update={"network": network}))


def _day_of(params: GenerationParams, wanted: str) -> RouteDay:
    if params.editorial_attempt_dir is None:
        raise ValueError("This film has no routes")
    routes = load_film_routes(params.editorial_attempt_dir, track_library())
    return next(day for day in routes.days if day.day.isoformat() == wanted)


def _journey(
    day: RouteDay, asked: UnitToDraw, params: GenerationParams
) -> tuple[Plane, Course, MakeRide]:
    """The way of a map, and what makes the ride over it once the country's shape is known."""
    lines = [piece.line for piece in day.pieces]
    plane = Plane.around(lines)
    course = Course.of(lines, plane)
    options = asked.unit.options
    size = detect_photo_resolution(params)
    fps = params.photo_fps or FILM_WITHOUT_VIDEO_FPS
    after = course.along_at(options["ends"])
    starts, ends = course.along_at(options["starts"]), after
    if options["whole"]:
        # The figures beside the line are the day's, so the line is too.
        starts, ends = 0.0, course.length
    moment = Moment(
        starts,
        ends,
        asked.seconds,
        seed=options["seed"],
        whole=options["whole"],
        tilted=asked.unit.effect == ROUTE_TILTED,
        travel=ALL_OF_IT_SECONDS if options["whole"] else TRAVEL_SECONDS,
        opens=after,
    )

    def ride(style: Style, height_at: HeightAt) -> Ride:
        return Ride(course, moment, style, size, fps, height_at)

    return plane, course, ride


def _painter(
    day: RouteDay, asked: UnitToDraw, params: GenerationParams, names: Mapping[str, str]
) -> Painter:
    plane, course, ride = _journey(day, asked, params)
    if not params.config.network.map_tiles:
        raise CannotDraw("its ground may not be asked for, or can't be had")
    country = mapped_country(
        plane,
        course,
        ride,
        ground_folder(params.config),
        BLUE,
        town=lambda: town_of([piece.line for piece in day.pieces], params.config),
    )
    if country is None:
        raise CannotDraw("its ground can't be had")
    said = _said(
        day, course, asked.unit.options, resolve_film_locale(params.config.title_screens.locale)
    )
    if asked.unit.options["whole"]:
        said = replace(said, places=_places(day, plane, course, names, country.ride))
    credit = " · ".join(
        filter(None, (country.credit, "" if said.credit in country.credit else said.credit))
    )
    return Painter(country.ride, country.terrain, replace(said, credit=credit))


def _places(
    day: RouteDay, plane: Plane, course: Course, names: Mapping[str, str], ride: Ride
) -> list[Place]:
    """The places the film's own pictures of the day name, each where it is itself. It comes up
    when the way is closest to it. One that Immich's list doesn't know for sure isn't named."""
    known = {asset_id: place for place in day.places for asset_id in place.asset_ids}
    named: dict[str, Place] = {}
    for picture in sorted(day.pictures, key=lambda picture: picture.at):
        name = map_name(names.get(picture.asset_id) or "")
        place = known.get(picture.asset_id)
        if name and place and is_placed(picture):
            x, y = (
                float(metres)
                for metres in plane.metres(np.asarray(place.latitude), np.asarray(place.longitude))
            )
            comes = course.nearest(x, y, float(ride.along[-1]))
            named.setdefault(name, Place(name, comes, x, y))
    return sorted(named.values(), key=lambda place: place.comes)


def _said(day: RouteDay, course: Course, options: Mapping[str, Any], locale: str) -> Said:
    """All the words of a map but the ground's credit, and the parts of the way they are about."""
    surface: str | None = None
    marked: tuple[tuple[float, float], ...] = ()
    if known := options.get("surface"):
        surface = surface_of(day, known["word"], known["share"], locale)
        # A mark is only drawn with the words that say what it is.
        if surface is not None:
            marked = tuple(
                (course.along_at(since), course.along_at(until))
                for since, until in known["stretches"]
            )
    credit = ROADS_CREDIT if marked else ""
    if options["whole"]:
        going = told_on_the_way(day, course, locale)
        return Said(totals_of(day, locale, surface), credit, marked, going=going)
    if surface is None:
        raise ValueError("This map has nothing to say")
    return Said((surface,), credit, marked)
