"""Draws a route map of the dynamic plan, and tells the film how the shots beside it join it.

The plan names a day and moments of it, never a place, and what is worth telling of its ground. The
way is read again from the kept track files, so a recording the owner deleted since is on no later
render either. Where its real ground may not be asked for or can't be had, it is on plain paper.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import replace
from itertools import zip_longest
from typing import TYPE_CHECKING, Any

import numpy as np

from immich_memories.generate_film_effects import routes_of
from immich_memories.generate_photos import detect_photo_resolution
from immich_memories.i18n import resolve_film_locale
from immich_memories.photos.photo_pipeline import film_still
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.drawn_joins import LANDING, TAKE_OFF, DrawnJoin
from immich_memories.processing.encoding_plan import intermediate_encoding_plan
from immich_memories.processing.ffmpeg_prober import FILM_WITHOUT_VIDEO_FPS
from immich_memories.processing.picture_mix import OrdinaryRgb
from immich_memories.route_map.block import Block
from immich_memories.route_map.country import (
    Country,
    MakeRide,
    closest_look,
    ground_for_all,
    mapped_country,
    on_plain_paper,
)
from immich_memories.route_map.course import Course
from immich_memories.route_map.facts import ground_folder, map_server, town_of
from immich_memories.route_map.grounds import Mark, look_of
from immich_memories.route_map.highlights import Highlight
from immich_memories.route_map.journey import HeightAt, Moment, Photo, Ride, Wait, eased
from immich_memories.route_map.lookup import cache_features
from immich_memories.route_map.named_ways import Passed, hardest_of, passed_on
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from immich_memories.route_map.names_on_route import (
    Names,
    feature_questions,
    features_on,
    names_on_route,
)
from immich_memories.route_map.pace import (
    ALL_OF_IT_SECONDS,
    FOLLOWED,
    MAP_SECONDS,
    READ_SECONDS,
    TOLD_AT_MOST,
    WAIT_SECONDS,
    piece_rides,
    piece_seconds,
)
from immich_memories.route_map.painter import Painter, Place, Said, label_of
from immich_memories.route_map.plane import Plane
from immich_memories.route_map.render import render_route
from immich_memories.route_map.roads import CREDIT as ROADS_CREDIT
from immich_memories.route_map.terrain import Style
from immich_memories.route_map.totals import Ground, parts_of, rows_of, surface_of
from immich_memories.route_map.words import Corner
from immich_memories.titles.map_look import BLUE
from immich_memories.titles.map_pins import Box
from immich_memories.titles.trip_stops import map_name
from immich_memories.tracks.pictures import is_placed
from immich_memories.tracks.routes import RouteDay

if TYPE_CHECKING:
    from immich_memories.config.loader import Config
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_dynamic import SourceMissing, Studio, UnitToDraw

__all__ = ["draw_route_map", "with_ground_for_all"]

logger = logging.getLogger(__name__)


def draw_route_map(
    asked: UnitToDraw, _clips: Sequence[AssemblyClip], studio: Studio
) -> AssemblyClip:
    """The map's own clip. Raises when it can't be drawn: the two shots then cut plainly."""
    params, unit = studio.params, asked.unit
    # Whatever goes wrong with this map, its ground isn't kept for the rest of the film.
    ground = studio.ground.copy()
    studio.ground.clear()
    if params.privacy_mode:
        raise ValueError("This film may not show where anybody was")
    day = _day_of(params, unit.options["day"])
    output = studio.directory / f"{unit.key}-{round(asked.seconds * 1000)}.mp4"
    plan = intermediate_encoding_plan(studio.settings.encoding_plan)

    pictures = _pictures(asked, studio)
    painter = _painter(day, asked, params, studio.names, pictures, ground=ground)
    studio.ground.update(ground)
    lost = {id(wait.picture) for wait in painter.without_room}
    pairs = zip(unit.extra, pictures, strict=True)
    if missing := [asset_id for asset_id, picture in pairs if id(picture) in lost]:
        raise _missing(missing, "has no room beside the way")
    if asked.sketch:
        painter.ride = painter.ride.standing()
    render_route(painter, output, plan, held=asked.sketch)
    _, after = unit.beside
    landing, opening = unit.options["leans"]
    # A returning map flies from its previous stop. A whole map may have no place for a shot.
    whole = unit.options.get("whole")
    fps = painter.ride.fps
    return AssemblyClip(
        path=output,
        duration=len(painter) / fps,
        sketch=asked.sketch,
        asset_id=unit.key,
        entered_by=None
        if whole and unit.options["starts"] is None
        else DrawnJoin(
            LANDING, unit.key, {"spots": painter.landing_spots(), "fps": fps, "tilt": landing}
        ),
        drawn_join=None
        if after is None or (whole and unit.options["ends"] is None)
        else DrawnJoin(
            TAKE_OFF,
            after,
            {"spots": painter.opening_spots(), "fps": fps, "tilt": opening},
        ),
    )


def with_ground_for_all(asked: Sequence[UnitToDraw], studio: Studio) -> Studio:
    """The studio to draw these units in: when the real ground of one of their maps can't be had,
    one that draws all of them on paper."""
    params = studio.params
    # The pieces of a map stand on one ground.
    maps = {
        _whole_map(each): each for each in asked if each.unit.effect in {ROUTE_TILTED, ROUTE_ABOVE}
    }.values()
    if not maps or params.privacy_mode or not params.config.network.map_tiles:
        return studio
    if len(maps) > 1 and (server := map_server(params.config)):
        _cache_names(maps, params, server)
    journeys = []
    for each in maps:
        # One that has no way to show is left out when it is drawn, and says why.
        with suppress(Exception):
            journeys.append(
                _journey(_day_of(params, each.unit.options["day"]), each, params, studio.names)[:3]
            )
    if not journeys or ground_for_all(journeys, ground_folder(params.config), BLUE):
        return studio
    return replace(studio, params=_asking_nobody(params))


def _cache_names(maps: Collection[UnitToDraw], params: GenerationParams, server: str) -> None:
    locale = resolve_film_locale(params.config.title_screens.locale)
    requests = []
    for each in maps:
        # A missing track drops just this map, as when building the journeys.
        with suppress(Exception):
            day = _day_of(params, each.unit.options["day"])
            lines = [piece.line for piece in day.pieces]
            course = Course.of(lines, Plane.around(lines))
            grounds = _grounds(day, course, each.unit.options, locale)
            requests.append(
                feature_questions(day, course, passed_on(course, lines, locale), grounds)
            )
    cache_features(server, ground_folder(params.config), requests)


def _asking_nobody(params: GenerationParams) -> GenerationParams:
    """The same film without other people's maps."""
    network = params.config.network.model_copy(update={"map_tiles": False})
    return replace(params, config=params.config.model_copy(update={"network": network}))


def _pictures(asked: UnitToDraw, studio: Studio) -> list[Photo]:
    """Read each photo in the film's transfer. Keep light above paper white through the draw."""
    plan = studio.settings.encoding_plan
    space = OrdinaryRgb(plan.target_transfer.value) if plan.hdr else None
    size = detect_photo_resolution(studio.params)
    box = (max(size), max(size))
    found: list[Photo] = []
    for asset_id in asked.unit.extra:
        still = None
        if (file := studio.pictures.get(asset_id)) is not None:
            with suppress(OSError, RuntimeError, ValueError):
                still = film_still(
                    file.path, box, studio.directory, film_transfer=plan.target_transfer
                )
        if still is None:
            raise _missing([asset_id], "can't be read")
        found.append(space.there(still.pixels) if space and still.plan.hdr else still.pixels)
    return found


def _missing(asset_ids: Sequence[str], why: str) -> SourceMissing:
    from immich_memories.generate_dynamic import SourceMissing

    return SourceMissing(*asset_ids, why=why)


def _day_of(params: GenerationParams, wanted: str) -> RouteDay:
    found = (day for day in routes_of(params).days if day.day.isoformat() == wanted)
    if (day := next(found, None)) is None:
        raise ValueError("The film has no route of that day any more")
    return day


def _journey(
    day: RouteDay,
    asked: UnitToDraw,
    params: GenerationParams,
    names: Mapping[str, str],
    pictures: Sequence[Photo] = (),
    unread: Collection[str] = (),
) -> tuple[Plane, Course, MakeRide, Said]:
    """The way of a map, what makes the ride over it once the country's shape is known, and what is
    said on it. The marker doesn't wait for what is `unread`: there was no room to write it."""
    lines = [piece.line for piece in day.pieces]
    plane = Plane.around(lines)
    course = Course.of(lines, plane)
    options = asked.unit.options
    size = detect_photo_resolution(params)
    fps = params.photo_fps or FILM_WITHOUT_VIDEO_FPS
    locale = resolve_film_locale(params.config.title_screens.locale)
    said = _said(day, course, options, locale, params.config)
    shown = [
        Wait(course.along_at(picture.options["at"]), WAIT_SECONDS, pixels)
        for picture, pixels in zip_longest(asked.unit.pictures, pictures)
    ]
    # A piece of a way that comes back through the film, or all of it at once.
    piece = options.get("piece")
    starts = course.along_at(piece["since"]) if piece and piece["since"] else 0.0
    ends = course.along_at(piece["until"]) if piece and piece["until"] else course.length
    if piece:
        share = (ends - starts) / course.length
        spare = asked.seconds - piece_seconds(share, last=not piece["until"])
        rides = piece_rides(share) + spare
    else:
        rides = ALL_OF_IT_SECONDS
        spare = asked.seconds - MAP_SECONDS - len(shown) * WAIT_SECONDS
    read = _read(said, course, spare, options, unread, (starts, ends))
    said = replace(said, places=[*said.places, *_places(day, plane, course, names)])
    if piece:
        rides -= sum(wait.seconds for wait in read)
        if piece["until"]:
            rides -= _reading_time(course, said, starts, ends, rides, read)
    moment = Moment(
        starts,
        ends,
        asked.seconds,
        seed=options["seed"],
        tilted=asked.unit.effect == ROUTE_TILTED,
        comes=None if options["starts"] is None else course.along_at(options["starts"]),
        opens=None if options["ends"] is None else course.along_at(options["ends"]),
        follows=bool(options.get("follows")),
        rides=rides,
        waits=[*shown, *read],
    )
    labels = [label_of(place, size) for place in said.first()]

    def room_for(corner: Corner) -> Box | None:
        return Block(said.rows, course.length, size, corner).box

    def ride(style: Style, height_at: HeightAt) -> Ride:
        return Ride(
            course, moment, style, size, fps, height_at, closest_look(plane), room_for, labels
        )

    if piece and piece["until"]:
        said = replace(said, goes_on=True)
    return plane, course, ride, said


def _reading_time(
    course: Course, said: Said, start: float, end: float, rides: float, waits: Sequence[Wait]
) -> float:
    """Reserve time inside this piece if its last name would flash under the next photo."""
    if not said.places or rides <= READ_SECONDS:
        return 0.0
    [late] = course.paced(start, end, eased(np.asarray([1 - READ_SECONDS / rides])))
    held = {wait.tells for wait in waits}
    return (
        READ_SECONDS
        if any(late < point.comes <= end and point.name not in held for point in said.places)
        else 0.0
    )


def _read(
    said: Said,
    course: Course,
    spare: float,
    options: Mapping[str, Any],
    unread: Collection[str],
    ridden: tuple[float, float],
) -> list[Wait]:
    """Where the marker waits for what is told of the way to be read, while there is time to spare:
    one thing after the other, each once all of it has gone by."""
    since = (1 - FOLLOWED) * course.length if options.get("follows") else ridden[0]
    ends = [(place.name, place.part.until if place.part else place.comes) for place in said.places]
    waits = [
        Wait(until, READ_SECONDS, tells=name)
        for name, until in ends
        if since <= until <= ridden[1]
        and (not ridden[0] or until > ridden[0])
        and name not in unread
    ]
    # The length on the beat may be a little less than what was asked for.
    return waits[: max(0, int(spare / READ_SECONDS + 0.25))]


def _painter(
    day: RouteDay,
    asked: UnitToDraw,
    params: GenerationParams,
    names: Mapping[str, str],
    pictures: Sequence[Photo] = (),
    unread: Collection[str] = (),
    ground: dict[str, Country] | None = None,
) -> Painter:
    plane, course, ride, said = _journey(day, asked, params, names, pictures, unread)
    ground, whole = {} if ground is None else ground, _whole_map(asked)
    kept = ground.get(whole)
    country = kept.under(ride) if kept else None
    if country is None and params.config.network.map_tiles:
        country = mapped_country(
            plane,
            course,
            ride,
            ground_folder(params.config),
            BLUE,
            town=lambda: town_of([piece.line for piece in day.pieces], params.config),
        )
    # Every piece of a map is seen by one camera. A ground takes much memory: there is never more
    # than one, and none after the last piece.
    ground.clear()
    if country and (asked.unit.options.get("piece") or {}).get("until"):
        ground[whole] = country
    country = country or on_plain_paper(course, ride, BLUE)
    credit = " · ".join(
        filter(None, (country.credit, "" if said.credit in country.credit else said.credit))
    )
    painter = Painter(country.ride, country.terrain, replace(said, credit=credit))
    told = painter.told
    tells = [wait.tells for wait in country.ride.moment.waits if wait.tells]
    # What found no room as a whole may be there with fewer words.
    silent = {words for words in tells if not told.intersection(_shorter(words))}
    if silent - set(unread):
        return _painter(day, asked, params, names, pictures, {*unread, *silent}, ground)
    return painter


def _whole_map(asked: UnitToDraw) -> str:
    """What the pieces of one map have in common."""
    options = asked.unit.options
    return f"{options['day']} {options['seed']} {asked.unit.effect}"


# Where on a part its name can stand, the best place first.
_ALONG_A_PART = (0.5, 0.75, 0.25, 1.0)


def _named_parts(
    day: RouteDay,
    course: Course,
    locale: str,
    at_most: int,
    grounds: Sequence[Ground],
    found: Names | None = None,
) -> list[Place]:
    """What the recording itself points out, each with its words where the middle of it is."""
    if found is None:
        passed = passed_on(course, [piece.line for piece in day.pieces], locale)
        found = names_on_route(day, course, locale, passed, grounds, [])
    named = [_on_the_way(each.name, each.along, course) for each in found.stops[:at_most]]
    other: list[Place] = []
    for part, words in parts_of(day, course, locale, at_most - len(named), found.climbs):
        first, *others = [
            _on_the_way(said, part.since + share * part.metres, course, part)
            for said in _shorter(words)
            for share in ((1.0,) if part.kind in {"mountain", "pass"} else _ALONG_A_PART)
        ]
        if part.name:
            others = [place._replace(comes=first.comes) for place in others]
            others += [place._replace(quiet=True) for place in (first, *others)]
        labels = named if part.notable else other
        labels.append(first._replace(others=others))
    sectors = [
        each
        for each in found.sectors
        if not any(place.part and place.part.name == each.name for place in named)
    ]
    hardest = hardest_of(sectors, course, at_most - len(named))
    named.extend(_sector_label(each, course) for each in hardest)
    for visit in found.visits:
        # Try smaller lettering at the same point. A pass has no measured stretch.
        label = _on_the_way(visit.name, visit.along, course)
        named.append(label._replace(others=[label._replace(quiet=True)]))
    return [*named, *other][:at_most]


def _sector_label(sector: Passed, course: Course) -> Place:
    """If the middle is crowded, try the same name elsewhere on the confirmed stretch."""
    middle = _on_the_way(sector.name, sector.along, course)
    if not sector.span:
        return middle
    start, end = sector.span
    choices = [
        _on_the_way(sector.name, start + share * (end - start), course)._replace(comes=middle.comes)
        for share in (*_ALONG_A_PART, 0.0)
    ]
    return middle._replace(others=[*choices[1:], *(p._replace(quiet=True) for p in choices)])


def _shorter(words: str) -> list[str]:
    """The same with less of it, for where there is no room."""
    said = words.split(" · ")
    return [" · ".join(said[:many]) for many in (len(said), 2, 1) if many <= len(said)]


def _on_the_way(name: str, along: float, course: Course, part: Highlight | None = None) -> Place:
    x, y = (float(metres) for metres in course.at(along))
    return Place(name, along, x, y, part)


def _places(day: RouteDay, plane: Plane, course: Course, names: Mapping[str, str]) -> list[Place]:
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
            comes = course.nearest(x, y, course.length)
            named.setdefault(name, Place(name, comes, x, y))
    return sorted(named.values(), key=lambda place: place.comes)


def _grounds(
    day: RouteDay, course: Course, options: Mapping[str, Any], locale: str
) -> list[Ground]:
    # A mark is only drawn with the words that say what it is.
    return [
        Ground(
            known["word"],
            known["share"],
            [
                Mark(course.along_at(since), course.along_at(until), look_of(known["word"]))
                for since, until in known["stretches"]
            ],
        )
        for known in (options.get("surface"), options.get("second_surface"))
        if known and surface_of(day, known["word"], known["share"], locale)
    ]


def _said(
    day: RouteDay,
    course: Course,
    options: Mapping[str, Any],
    locale: str,
    config: Config | None = None,
) -> Said:
    """All the words of a map but the ground's credit, and the parts of the way they are about."""
    grounds = _grounds(day, course, options, locale)
    marked = [mark for ground in grounds for mark in ground.marks]
    passed = passed_on(course, [piece.line for piece in day.pieces], locale)
    elements = features_on(day, course, passed, grounds, config)
    found = names_on_route(day, course, locale, passed, grounds, elements)
    credit = ROADS_CREDIT if marked or elements else ""
    # Surface readings already have a row. A stretch with a verified name gets its own turn.
    limit = max(TOLD_AT_MOST - len(grounds), len(found.landmarks(day, course)))
    parts = _named_parts(day, course, locale, limit, grounds, found)
    return Said(
        rows_of(
            day,
            course,
            locale,
            grounds,
            options.get("seed", 0),
            continuous=bool(options.get("piece")),
        ),
        credit,
        marked,
        parts,
    )
