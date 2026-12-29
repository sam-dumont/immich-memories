"""Animated satellite map fly-over — van Wijk smooth zoom (d3.interpolateZoom)."""

from __future__ import annotations

import contextlib
import logging
import math
import subprocess
from collections import deque
from collections.abc import Callable, Generator, Iterable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import groupby, starmap
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw

from immich_memories.processing.encoding_plan import EncodingPlan
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import EncodeFailed, apply_hardware_encode
from immich_memories.processing.map_move_timing import MapMoveTiming
from immich_memories.processing.memory_budget import (
    available_cpus,
    map_views_at_once,
    memory_budget,
)
from immich_memories.processing.software_fallback import falls_back_to_software
from immich_memories.processing.trip_opening import TripOpening
from immich_memories.route_map.ink import Pixels, rim_of
from immich_memories.route_map.words import Corner, credit_lines, in_corner, quietest, write
from immich_memories.titles.ffmpeg_pipe import StderrDrain

from .encoding import standalone_title_encoding_plan, title_color_filter, title_encoder_args
from .font_chain import title_font
from .fonts import bundled_font_path
from .map_colours import MapInk
from .map_hops import gently
from .map_look import BLUE, ON_PAPER, ink_on
from .map_paper import on_paper
from .map_pins import CLEAR, QUIET, Box, Font, Pin, by_weight, draw_spots, spot_of, with_room
from .map_relief import Relief
from .map_renderer import fit_title_lines, overlay_composite
from .map_tiles import PICTURE_CREDIT, SATELLITE_URL, CachedStaticMap, TilePrefetcher, tile_cache
from .map_view import seen_from_above, tiles_of_view
from .map_way import Floats, MapWay
from .satellite_views import Camera, StillViews, clear_of, fading, title_on_a_band

logger = logging.getLogger(__name__)

_FROM_ABOVE = 6.0  # How much wider a view starts that has nowhere to come from
_CITY_ZOOM = 14  # Reference framing at 1080p; more pixels need a higher tile zoom.
_MAX_TILE_ZOOM = 19
_MIN_ZOOM_FLOOR = 3  # Never zoom out past this
_AROUND_PINS = 1.5  # Room around the stops of a view; 2 leaves them lost in it
_MUCH_EMPTIER = 0.1  # So much more room on one side is where the words go
_AROUND_WAY = 1.45  # The whole of a trip fills about two thirds of the frame
# The share of the way over which a place on it comes up.
_COMES_UP = 0.03
# An opening with the whole way: the part of the flight after which the title goes and the point
# sets off.
_SETS_OFF = 0.85
# Long enough to read a title; then the map has the frame to itself.
_TITLE_SECONDS = 3.8
_RHO = math.sqrt(2)  # Zoom/pan trade-off (d3 default)

_ViewInterp = Callable[[float], tuple[float, float, float]]
# Frames rendered so far and the card's total, for a caller that reports progress.
FrameProgress = Callable[[int, int], None]
# A 4K frame takes about a second on a CPU: report often enough that a stall guard sees motion.
_FRAME_REPORT_EVERY = 10
# Distinct map views whose tiles are fetched while the current frame renders; the tile
# cache's memory budget caps it further.
_LOOKAHEAD_VIEWS = 8
# A card's name sits in the lower third in either orientation, clear of the pin in the middle.
_CARD_LABEL_Y = 0.72
_TITLE_FADE_SECONDS = 0.5
# Of the frame's height, over a stop that stands above a title.
_NAME_ROOM = 0.12
# Font floor as a fraction of frame width: 18px at a 1080-wide frame, so a 4K render does not
# stop shrinking at a 1080p-sized minimum.
_MIN_CARD_FONT_RATIO = 18 / 1080


@dataclass
class _FlyConfig:
    """Animation state: interpolators, pins, overlay, dimensions."""

    interps: list[_ViewInterp] = field(default_factory=list)
    pins: list[Pin] = field(default_factory=list)
    title_overlay: Image.Image | None = None
    width: int = 1920
    height: int = 1080
    dest_zoom: float = 9.0  # zoom level at destination (pins reference size)
    # Graphics drawn straight onto the tiles, so they need the HDR ceiling (#506)
    ink: MapInk = ON_PAPER
    # What was really travelled: it grows behind the point.
    way: MapWay | None = None
    relief: Relief | None = None
    # The same for all of the flight, coarser: what it flies over before it comes down.
    below: Relief | None = None
    # What the map says once the point has arrived, in the quietest corner, and what goes with
    # the point: the words for a share of the way.
    totals: Sequence[str] = ()
    going: Callable[[float], str] | None = None
    corner: Corner = (False, False)


class _Beat(NamedTuple):
    """A frame of a map: how far the flight is, how much of the way is drawn (None: as far as the
    camera is), and how much shows of the title and of the totals."""

    flight: float
    way: float | None
    title: float
    told: float = 0.0


# -- Web Mercator (zoom-0 pixel space, 256 px = world) ---------------------


def _to_world(lat: float, lon: float) -> tuple[float, float]:
    """(lat, lon) → zoom-0 pixel coords."""
    x = (lon + 180.0) / 360.0 * 256.0
    lat_r = math.radians(max(-85.0, min(85.0, lat)))
    y = (1.0 - math.log(math.tan(lat_r) + 1.0 / math.cos(lat_r)) / math.pi) / 2.0 * 256.0
    return x, y


def _to_latlon(wx: float, wy: float) -> tuple[float, float]:
    """Zoom-0 pixel coords → (lat, lon)."""
    lon = wx / 256.0 * 360.0 - 180.0
    n = math.pi - 2.0 * math.pi * wy / 256.0
    return math.degrees(math.atan(math.sinh(n))), lon


def _geo_to_screen(
    pin_lat: float,
    pin_lon: float,
    cam_lat: float,
    cam_lon: float,
    zoom: float,
    w: int,
    h: int,
) -> tuple[float, float]:
    """(lat, lon) → where on the screen, given the camera state."""
    pw, py_w = _to_world(pin_lat, pin_lon)
    cw, cy_w = _to_world(cam_lat, cam_lon)
    scale = 2.0**zoom
    return w / 2 + (pw - cw) * scale, h / 2 + (py_w - cy_w) * scale


def _van_wijk(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    rho: float = _RHO,
) -> _ViewInterp:
    """Optimal zoom+pan: (cx,cy,w) views → f(t) interpolator."""
    ux0, uy0, w0 = p0
    ux1, uy1, w1 = p1
    dx, dy = ux1 - ux0, uy1 - uy0
    d2 = dx * dx + dy * dy
    rho2, rho4 = rho * rho, rho**4

    if d2 < 1e-12:
        s_tot = math.log(w1 / w0) / rho if w0 > 0 and w1 > 0 else 0.0

        def _pure_zoom(t: float) -> tuple[float, float, float]:
            return ux0 + t * dx, uy0 + t * dy, w0 * math.exp(rho * t * s_tot)

        return _pure_zoom

    d1 = math.sqrt(d2)
    b0 = (w1 * w1 - w0 * w0 + rho4 * d2) / (2.0 * w0 * rho2 * d1)
    b1 = (w1 * w1 - w0 * w0 - rho4 * d2) / (2.0 * w1 * rho2 * d1)
    r0 = math.log(math.sqrt(b0 * b0 + 1.0) - b0)
    r1 = math.log(math.sqrt(b1 * b1 + 1.0) - b1)
    s_tot = (r1 - r0) / rho
    coshr0 = math.cosh(r0)
    sinhr0 = math.sinh(r0)

    def _zoom_pan(t: float) -> tuple[float, float, float]:
        s = t * s_tot
        u = w0 / (rho2 * d1) * (coshr0 * math.tanh(rho * s + r0) - sinhr0)
        return ux0 + u * dx, uy0 + u * dy, w0 * coshr0 / math.cosh(rho * s + r0)

    return _zoom_pan


def _linear_pan(p0: tuple[float, float, float], p1: tuple[float, float, float]) -> _ViewInterp:
    """Straight pan at fixed zoom for short distances."""
    ux0, uy0, w0 = p0
    ux1, uy1, _ = p1
    w_use = max(w0, p1[2])  # wider viewport so both points stay visible

    # No easing here: every caller hands in progress the map-move schedule already eased.
    def _pan(t: float) -> tuple[float, float, float]:
        return ux0 + t * (ux1 - ux0), uy0 + t * (uy1 - uy0), w_use

    return _pan


def _pick_interpolator(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
) -> _ViewInterp:
    """Pull back for a route that does not fit the close endpoint view; otherwise pan."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    d = math.sqrt(dx * dx + dy * dy)
    if d * 1.5 <= min(p0[2], p1[2]):
        logger.info("Short hop — linear pan within the city view")
        return _linear_pan(p0, p1)
    return _van_wijk(p0, p1)


# ---------------------------------------------------------------------------
# Per-frame rendering
# ---------------------------------------------------------------------------


def _draw_way(
    frame: Pixels,
    cam_lat: float,
    cam_lon: float,
    zoom: float,
    cfg: _FlyConfig,
    share: float | None = None,
) -> None:
    """The recorded way under the pins, up to this share of it or as far as the camera is."""
    if cfg.way is None:
        return
    camera, scale = _to_world(cam_lat, cam_lon), 2.0**zoom

    def to_pixels(latitudes: Floats, longitudes: Floats) -> tuple[Floats, Floats]:
        east = (longitudes + 180.0) / 360.0 * 256.0
        north = np.arcsinh(np.tan(np.radians(np.clip(latitudes, -85.0, 85.0))))
        south = (1.0 - north / math.pi) / 2.0 * 256.0
        return (
            cfg.width / 2 + (east - camera[0]) * scale,
            cfg.height / 2 + (south - camera[1]) * scale,
        )

    if share is None:
        share = _travelled(cfg.way, camera, cfg)
    cfg.way.draw(frame, to_pixels, share, ink=cfg.ink)


def _travelled(way: MapWay, camera: tuple[float, float], cfg: _FlyConfig) -> float:
    """The share of the way behind a point that goes with the camera."""
    left = math.dist(camera, cfg.interps[-1](1.0)[:2])
    whole = _flight_with_the_way(way, cfg)
    return min(1.0, max(0.0, 1.0 - left / whole)) if whole > 0 else 1.0


def _flight_with_the_way(way: MapWay, cfg: _FlyConfig) -> float:
    """How far the camera still flies once the way's start is in sight, in world pixels."""
    east, south = _to_world(*way.start)
    fly = cfg.interps[0]
    landed = fly(1.0)[:2]
    for x, y, wide in map(fly, np.linspace(0.0, 1.0, 101).tolist()):
        if abs(east - x) < wide / 2 and abs(south - y) < wide * cfg.height / cfg.width / 2:
            return math.dist((x, y), landed)
    return 0.0


def _draw_pins(
    frame: Pixels,
    cam_lat: float,
    cam_lon: float,
    zoom: float,
    cfg: _FlyConfig,
    progress: float = 1.0,
    share: float | None = None,
) -> None:
    """The places and their names, near the landing's zoom. With a way, each as the point gets
    there: a map doesn't tell where it goes next."""
    pin_alpha = max(0.0, min(1.0, (zoom - cfg.dest_zoom + 2.5) / 2.5))
    if not cfg.pins or pin_alpha < 0.05:
        return
    size, way = (cfg.width, cfg.height), cfg.way
    if way is not None and share is None:
        share = _travelled(way, _to_world(cam_lat, cam_lon), cfg)

    def come(pin: Pin) -> float:
        if way is None or share is None:
            return 1.0
        since = min(way.reached((pin.lat, pin.lon)), 1.0 - _COMES_UP)
        return min(1.0, max(0.0, (share - since) / _COMES_UP))

    spots = [
        (
            spot_of(pin, _geo_to_screen(pin.lat, pin.lon, cam_lat, cam_lon, zoom, *size), size),
            pin_alpha * pin.share(progress) * come(pin),
        )
        for pin in cfg.pins
    ]
    draw_spots(frame, spots, cfg.ink)


def _ground_at(flight: float, cfg: _FlyConfig) -> Image.Image:
    """The land at a point of the flight, without anything on it."""
    lat, lon, zoom = _view_at(flight, cfg.interps, len(cfg.interps), cfg.width)
    return _on_paper(seen_from_above(lat, lon, zoom, cfg.width, cfg.height), (lat, lon, zoom), cfg)


def _on_paper(
    view: Image.Image, seen_from: tuple[float, float, float], cfg: _FlyConfig
) -> Image.Image:
    lat, lon, zoom = seen_from
    known = None
    if cfg.relief is not None:
        from_here = (*_to_world(lat, lon), cfg.width / 2.0**zoom)
        known = cfg.relief.seen(from_here, view.size)
        if cfg.below is not None:
            known = known._replace(around=cfg.below.seen(from_here, view.size))
    return on_paper(view, BLUE, known)


def _drawn_on(ground: Image.Image, beat: _Beat, cfg: _FlyConfig) -> Image.Image:
    """A frame: the way so far, the places it has come to, and the words."""
    view = _view_at(beat.flight, cfg.interps, len(cfg.interps), cfg.width)
    pixels = np.array(ground.convert("RGB"))
    _draw_way(pixels, *view, cfg, beat.way)
    _draw_pins(pixels, *view, cfg, beat.flight, beat.way)
    size = cfg.width, cfg.height
    words = [(line, 1.0) for line in credit_lines(_credit_of(cfg), size, cfg.corner)]
    counts = cfg.going is not None and beat.way is not None and bool(cfg.totals)
    lines = in_corner(cfg.totals, size, cfg.corner)
    words += [(line, beat.told) for line in (lines[1:] if counts else lines)]
    if counts and cfg.going is not None and beat.way:
        # It runs up to the first of the totals and stays there, in the same place.
        so_far = in_corner((cfg.going(beat.way), *cfg.totals[1:]), size, cfg.corner)
        words.append((so_far[0], min(1.0, beat.way / _COMES_UP)))
    write(pixels, words, cfg.ink)
    frame = Image.fromarray(pixels)
    if cfg.title_overlay is not None and beat.title > 0.01:
        frame = overlay_composite(frame, cfg.title_overlay, beat.title)
    return frame


def _credit_of(cfg: _FlyConfig) -> str:
    """Whose pictures and heights are on the map; nobody's on one without them."""
    named = PICTURE_CREDIT if len(tile_cache) else "", cfg.relief.credit if cfg.relief else ""
    return " · ".join(filter(None, named))


def _city_view_width(width: int, height: int) -> float:
    # Keep the short side's geographic span, including when the film is portrait.
    return 1080.0 / 2**_CITY_ZOOM * width / min(width, height)


def _destination_overview(
    destinations: list[tuple[float, float]],
    width: int,
    height: int,
    padding: float = _AROUND_PINS,
    free: tuple[float, float] = (0.0, 1.0),
) -> tuple[float, float, float]:
    """Compute the (wx, wy, w) view that shows every destination inside `free`.

    `free` is the band of the frame's height, as shares from the top, where the stops may sit:
    the part the trip title leaves open. The view is widened until the stops fit that band and
    shifted so they sit in its middle.
    """
    worlds = list(starmap(_to_world, destinations))
    wxs, wys = [v[0] for v in worlds], [v[1] for v in worlds]
    cx = (max(wxs) + min(wxs)) / 2
    cy = (max(wys) + min(wys)) / 2
    span_x = (max(wxs) - min(wxs)) if len(wxs) > 1 else 0.0
    span_y = (max(wys) - min(wys)) if len(wys) > 1 else 0.0
    top, bottom = free
    w_overview = max(span_x * padding, span_y * (width / height) * padding / (bottom - top))
    # Clamp: min zoom _CITY_ZOOM (close), max zoom _MIN_ZOOM_FLOOR (world)
    w_overview = max(
        _city_view_width(width, height), min(width / (2.0**_MIN_ZOOM_FLOOR), w_overview)
    )
    # Screen y grows with world y, so moving the camera south lifts the stops up the frame.
    visible_h = w_overview * height / width
    return cx, cy + (0.5 - (top + bottom) / 2) * visible_h, w_overview


def _pins_with_room(cfg: _FlyConfig) -> list[Pin]:
    """The pins the landed view has room for, beside each other and the words, each from the
    point of the flight where nothing crosses it any more."""
    size = cfg.width, cfg.height
    views = []
    for progress in np.linspace(0.0, 1.0, 201).tolist():
        lat, lon, zoom = _view_at(progress, cfg.interps, len(cfg.interps), cfg.width)
        views.append(
            (progress, [_geo_to_screen(p.lat, p.lon, lat, lon, zoom, *size) for p in cfg.pins])
        )
    words = [
        *in_corner(cfg.totals, size, cfg.corner),
        *credit_lines(_credit_of(cfg), size, cfg.corner),
    ]
    taken = [Box(*line.box) for line in words]
    return with_room(cfg.pins, views, taken, size, _way_at_rest(cfg))


def _way_at_rest(cfg: _FlyConfig) -> Floats:
    """Where the way is on the landed view."""
    lat, lon, zoom = _view_at(1.0, cfg.interps, len(cfg.interps), cfg.width)
    size = cfg.width, cfg.height
    places = [
        _geo_to_screen(float(a), float(b), lat, lon, zoom, *size)
        for line in (cfg.way.lines if cfg.way else ())
        for a, b in zip(*(numbers[:: max(1, len(line[0]) // 800)] for numbers in line), strict=True)
    ]
    return np.array(places).reshape(-1, 2)


def _empty_side(way: Floats, wide: int) -> bool | None:
    """Whether the right side is the empty one beside the way; None when neither is."""
    if not len(way):
        return None
    left, right = float(way[:, 0].min()) / wide, 1 - float(way[:, 0].max()) / wide
    return None if abs(left - right) < _MUCH_EMPTIER else right > left


def _on_its_ground(cfg: _FlyConfig) -> _FlyConfig:
    """The map with an ink that reads on the ground it lands on, and its words in the best corner."""
    ground = np.asarray(_ground_at(1.0, cfg))
    w, h = cfg.width, cfg.height
    way = _way_at_rest(cfg)
    at = way.astype(int)
    at = at[np.all((at >= 0) & (at < (w, h)), axis=1)]
    middle = ground[h // 3 : -h // 3, w // 3 : -w // 3]
    ink = ink_on(ground[at[:, 1], at[:, 0]] if len(at) > 20 else middle, BLUE)
    return replace(cfg, ink=ink, corner=quietest(cfg.totals, ground, way, ink, _empty_side(way, w)))


def _hills_under(cfg: _FlyConfig, folder: Path | None, since: float = 0.0) -> _FlyConfig:
    """The map with the hills and waters of its flight from `since` on, where they can be had."""
    if folder is None:
        return cfg

    def under(start: float) -> Relief | None:
        views = [cfg.interps[0](share) for share in np.linspace(start, 1.0, 25).tolist()]
        return Relief.under(views, cfg.height / cfg.width, BLUE, folder)

    relief = under(since)
    below = under(0.0) if since > 0 and relief is not None else None
    return replace(cfg, relief=relief, below=below)


def land_at_rest(
    here: tuple[float, float, float], size: tuple[int, int], ground: Path | None
) -> tuple[Pixels, str, MapInk]:
    """The land of a map that stands still, whose data is on it, and the ink that reads on it."""
    cfg = _FlyConfig(interps=[lambda _: here], width=size[0], height=size[1])
    cfg = _on_its_ground(_hills_under(cfg, ground))
    return np.array(_ground_at(1.0, cfg).convert("RGB")), _credit_of(cfg), cfg.ink


def _opening_beats(
    opening: TripOpening, timing: MapMoveTiming, pace: Callable[[float], float], fps: float
) -> list[_Beat]:
    """The flight with the title up; then the camera stands still while the point goes all the
    way at its `pace`; then the totals."""
    before = opening.seconds - opening.stands
    lands = before - opening.travels
    sets_off = lands * _SETS_OFF
    untitled = min(sets_off, _TITLE_SECONDS)
    flight = replace(timing, hold_seconds=opening.seconds - lands).schedule(opening.seconds, fps)
    beats = []
    for number, flown in enumerate(flight):
        at = number / fps
        title = min(at / _TITLE_FADE_SECONDS, (untitled - at) / _TITLE_FADE_SECONDS, 1.0)
        told = (at - before) / _TITLE_FADE_SECONDS
        beats.append(_Beat(flown, pace(at - sets_off), max(0.0, title), min(1.0, max(0.0, told))))
    return beats


def _flight_to(
    stops: list[tuple[float, float]],
    leaves: tuple[float, float, float],
    title: str,
    size: tuple[int, int],
    way: MapWay | None,
) -> tuple[_ViewInterp, float]:
    """The camera's flight to the first stop, or to all of the trip where its `way` is shown, and
    how wide the view is that it lands on."""
    if way is not None:
        around = _destination_overview(stops + way.corners, *size, _AROUND_WAY)
        return _pick_interpolator(leaves, around), around[2]
    # The stop and its name stand over the title.
    landing = _destination_overview(stops, *size, free=_over_the_title(title, *size))
    if math.dist(leaves[:2], landing[:2]) < landing[2] * 1e-6:
        # Nobody said where home is: down from above the only place.
        leaves = (*leaves[:2], leaves[2] * _FROM_ABOVE)
    return _pick_interpolator(leaves, landing), landing[2]


def create_map_fly_video(
    departure: tuple[float, float],
    destinations: list[tuple[float, float]],
    title_text: str,
    output_path: Path,
    width: int = 1920,
    height: int = 1080,
    duration: float = 7.0,
    fps: float = 30.0,
    timing: MapMoveTiming | None = None,
    encoding_plan: EncodingPlan | None = None,
    destination_names: list[str] | None = None,
    animated_background: bool = True,
    frame_progress: FrameProgress | None = None,
    way: MapWay | None = None,
    opening: TripOpening | None = None,
    ground: Path | None = None,
    totals: Sequence[str] = (),
    going: Callable[[float], str] | None = None,
) -> Path:
    """Fly from home to the first trip stop, then hold close on it with the trip title.

    `way` is what was recorded of the trip. With an `opening` the title goes with the flight, the
    camera lands on all of the trip, the point travels it with `going` beside it, every stop
    there is room for comes up as it gets there, and `totals` stand at the end. `ground` is the
    folder of the heights and the land cover, None when nobody may be asked for them.

    Van Wijk smooth zoom for a long flight, a pan for a short one, eased by the
    map-move schedule so the last `timing.hold_seconds` sit still on the first
    stop with the trip title up. Without an `opening`, later stops arrive with their own location
    cards. Without `animated_background` three still satellite views stand in the flight's place,
    and only their tiles are asked for.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    timing = timing or MapMoveTiming()
    logger.info("Map fly: %d stops (%.1fs, %dx%d)", len(destinations), duration, width, height)

    overview = way is not None and opening is not None
    stops = destinations if overview else destinations[:1]
    # Only named stops get a pin: an unlabelled dot tells the viewer nothing.
    names = destination_names or []
    wanted = opening.named if overview and opening is not None else range(len(stops))
    pins = [
        Pin(*stops[wanted[i]], names[wanted[i]], letters=CLEAR if overview else QUIET)
        for i in by_weight(len(wanted))
        if wanted[i] < len(names) and names[wanted[i]]
    ]

    leaves = (*_to_world(*departure), _city_view_width(width, height))
    if not animated_background:
        views = _still_views(title_text, pins, (width, height), encoding_plan)
        landing = _destination_overview(stops, width, height, free=clear_of(views.title))
        flown = timing.schedule(duration, fps)
        _stand_still(
            views,
            _pick_interpolator(leaves, landing),
            flown,
            fps,
            output_path,
            encoding_plan,
            titled=True,
            frame_progress=frame_progress,
        )
        return output_path
    interp, landed = _flight_to(
        stops, leaves, title_text, (width, height), way if overview else None
    )
    cfg = _FlyConfig(
        interps=[interp],
        pins=pins,
        width=width,
        height=height,
        dest_zoom=math.log2(width / landed),
        way=way,
        totals=totals if overview else (),
        going=going if overview else None,
    )
    tile_cache.release()
    # Home may be a continent away: the hills are those of the trip.
    cfg = _on_its_ground(_hills_under(cfg, ground, 1.0))
    cfg.title_overlay = _render_title_overlay(title_text, width, height, ink=cfg.ink)
    if way is not None and opening is not None:
        cfg.pins = _pins_with_room(cfg)
        travels = opening.seconds - opening.stands
        travels -= (travels - opening.travels) * _SETS_OFF
        beats = _opening_beats(opening, timing, lambda at: gently(at / travels), fps)
    else:
        title_in = max(1, round(_TITLE_FADE_SECONDS * fps))
        # The title rises with the take-off and stays: the hold is where it is read.
        beats = [
            _Beat(flown, None, min(1.0, number / title_in))
            for number, flown in enumerate(timing.schedule(duration, fps))
        ]
    rendered = _create_map_video(cfg, output_path, beats, fps, encoding_plan, frame_progress)
    logger.info("Map fly done: %d frames (%d rendered)", len(beats), rendered)
    return output_path


def create_map_move_video(
    came_from: tuple[float, float],
    destination: tuple[float, float],
    label: str,
    output_path: Path,
    duration: float,
    width: int = 1920,
    height: int = 1080,
    fps: float = 30.0,
    timing: MapMoveTiming | None = None,
    encoding_plan: EncodingPlan | None = None,
    animated_background: bool = True,
    frame_progress: FrameProgress | None = None,
    way: MapWay | None = None,
    ground: Path | None = None,
) -> Path:
    """A location card: fly from the last place to this one, then hold on it with its name.

    `way` is what was recorded between the two; it grows as the camera travels.

    Both endpoints show the town close up, with the same geographic framing at
    every resolution. Longer routes pull back and descend again; a hop already
    inside the city view pans. The name fades in as the camera lands. Without
    `animated_background` three still satellite views stand in the flight's place.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    timing = timing or MapMoveTiming()
    w_card = _city_view_width(width, height)
    start = (*_to_world(*came_from), w_card)
    end = (*_to_world(*destination), w_card)
    flight, pins = _pick_interpolator(start, end), [Pin(lat=destination[0], lon=destination[1])]
    if not animated_background:
        views = _still_views(label, pins, (width, height), encoding_plan, anchor=_CARD_LABEL_Y)
        flown = timing.schedule(duration, fps)
        _stand_still(
            views,
            flight,
            flown,
            fps,
            output_path,
            encoding_plan,
            titled=False,
            frame_progress=frame_progress,
        )
        return output_path
    cfg = _FlyConfig(
        interps=[flight],
        pins=pins,
        width=width,
        height=height,
        dest_zoom=math.log2(width / w_card),
        way=way,
    )
    tile_cache.release()
    cfg = _on_its_ground(_hills_under(cfg, ground))
    cfg.title_overlay = _render_title_overlay(
        label, width, height, anchor=_CARD_LABEL_Y, ink=cfg.ink
    )
    beats = [
        _Beat(flown, None, named)
        for flown, named in zip(
            timing.schedule(duration, fps), timing.label_alphas(duration, fps), strict=True
        )
    ]
    rendered = _create_map_video(cfg, output_path, beats, fps, encoding_plan, frame_progress)
    logger.info(
        "Map move card: %d frames (%d rendered), %.1fs",
        len(beats),
        rendered,
        duration,
    )
    return output_path


def _still_views(
    words: str,
    pins: list[Pin],
    size: tuple[int, int],
    plan: EncodingPlan | None,
    anchor: float | None = None,
) -> StillViews:
    def on_screen(pin: Pin, camera: Camera) -> tuple[float, float]:
        return _geo_to_screen(pin.lat, pin.lon, *camera, *size)

    hdr = bool(plan and plan.hdr)
    return StillViews(pins, title_on_a_band(words, size, hdr, anchor), size, hdr, on_screen)


def _stand_still(
    views: StillViews,
    way: _ViewInterp,
    flown: list[float],
    fps: float,
    output_path: Path,
    plan: EncodingPlan | None,
    *,
    titled: bool,
    frame_progress: FrameProgress | None,
) -> None:
    """Three views of the way instead of the flight. The last one has the title; `titled` says
    whether the ones before it do."""
    total = len(flown)
    lands = next((number for number, share in enumerate(flown) if share == 1.0), total - 1)
    tile_cache.release()
    try:
        drawn = [
            views.drawn(_view_at(share, [way], 1, views.size[0]), titled=titled or share == 1.0)
            for share in (0.0, 0.5, 1.0)
        ]
    finally:
        tile_cache.release()
    frames = partial(fading, drawn, total, fps, lands)
    encode_map_frames(frames, views.size, total / fps, fps, output_path, plan)
    if frame_progress is not None:
        frame_progress(total, total)
    logger.info("Map in still views: %d frames (3 rendered)", total)


def _view_at(
    t: float,
    interps: list[_ViewInterp],
    n: int,
    w: int,
) -> tuple[float, float, float]:
    """Get (lat, lon, zoom) at animation time t ∈ [0, 1]."""
    seg_t = t * n
    idx = min(int(seg_t), n - 1)
    local = max(0.0, min(1.0, seg_t - idx))

    wx, wy, vw = interps[idx](local)
    lat, lon = _to_latlon(wx, wy)
    zoom = math.log2(w / vw) if vw > 0 else float(_CITY_ZOOM)
    return lat, lon, max(float(_MIN_ZOOM_FLOOR), min(float(_MAX_TILE_ZOOM), zoom))


def _pictures(views: list[Camera], size: tuple[int, int]) -> Generator[Image.Image]:
    """What each of these views shows, while the tiles of the ones after it are fetched."""
    with TilePrefetcher(CachedStaticMap(1, 1, url_template=SATELLITE_URL)) as prefetch:
        for number, view in enumerate(views, 1):
            for coming in views[number : number + _LOOKAHEAD_VIEWS]:
                prefetch.ahead(tiles_of_view(*coming, *size))
            yield seen_from_above(*view, *size)


def _lands(flights: list[float], cfg: _FlyConfig) -> Generator[Image.Image]:
    """The land of each of these views, in their order, a few of them printed side by side.

    The pictures are put together here, one view after another, for their store is one thread's.
    Printing them on paper asks nothing but the view, so a view is the same whoever is done first.
    """
    size, budget = (cfg.width, cfg.height), memory_budget()
    at_once = map_views_at_once(size, budget.size if budget else None, cpus=available_cpus())
    views = [_view_at(flight, cfg.interps, len(cfg.interps), cfg.width) for flight in flights]
    printed: deque[Future[Image.Image]] = deque()
    with (
        contextlib.closing(_pictures(views, size)) as pictures,
        ThreadPoolExecutor(at_once, thread_name_prefix="map-paper") as printers,
    ):
        for view, picture in zip(views, pictures, strict=True):
            if len(printed) == at_once:
                yield printed.popleft().result()
            printed.append(printers.submit(_on_paper, picture, view, cfg))
        for land in printed:
            yield land.result()


class _CardFrames:
    """A card's frames as raw RGB, each view of the land and each frame made once.

    While the camera stands still the land is the same, and a frame like the one before is the
    same bytes, so a still hold costs one render.
    """

    def __init__(self, cfg: _FlyConfig, beats: list[_Beat]) -> None:
        self._cfg = cfg
        # One for each time the camera stands somewhere else than in the frame before.
        flights = [flight for flight, _ in groupby(beat.flight for beat in beats)]
        self._lands = _lands(flights, cfg)
        self._land: tuple[float, Image.Image] | None = None
        self._last: tuple[_Beat, bytes] | None = None
        self.rendered = 0

    def at(self, beat: _Beat) -> bytes:
        """The frame of a beat. They are asked for in the order of the card."""
        if self._land is None or self._land[0] != beat.flight:
            self._land = (beat.flight, next(self._lands))
            self.rendered += 1
        if self._last is None or self._last[0] != beat:
            self._last = (beat, _drawn_on(self._land[1], beat, self._cfg).tobytes())
        return self._last[1]

    def close(self) -> None:
        self._lands.close()


@falls_back_to_software
def _pipe_frames(
    cfg: _FlyConfig,
    output_path: Path,
    beats: list[_Beat],
    fps: float,
    encoding_plan: EncodingPlan | None,
    frame_progress: FrameProgress | None = None,
) -> int:
    """Render each frame's map, lay the overlay on it, and pipe raw RGB to FFmpeg.

    Reports every tenth frame to ``frame_progress``. Returns the maps rendered.
    """
    plan = encoding_plan or standalone_title_encoding_plan()
    total = len(beats)
    duration = total / fps
    w, h = cfg.width, cfg.height

    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-s",
        f"{w}x{h}",
        "-pix_fmt",
        "rgb24",
        "-r",
        str(fps),
        "-i",
        "-",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo",
        "-vf",
        title_color_filter(plan),
        *title_encoder_args(plan),
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-t",
        str(duration),
        "-movflags",
        "+faststart",
        str(output_path),
    ]

    cmd = with_cpu_threads(apply_hardware_encode(cmd, pixel_format=plan.pixel_format))

    proc = subprocess.Popen(  # noqa: S603
        cmd,
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None  # noqa: S101
    stderr_drain = StderrDrain(proc).start()

    frames = _CardFrames(cfg, beats)
    with contextlib.closing(frames), contextlib.suppress(BrokenPipeError):
        for i, beat in enumerate(beats):
            proc.stdin.write(frames.at(beat))
            if i % 30 == 0:
                logger.info("Map fly %d/%d (%d tiles)", i, total, len(tile_cache))
            if frame_progress is not None and (i + 1) % _FRAME_REPORT_EVERY == 0:
                frame_progress(i + 1, total)

    proc.stdin.close()
    proc.wait()
    stderr_tail = stderr_drain.stop()
    if proc.returncode != 0:
        raise EncodeFailed(f"Map fly FFmpeg failed: {stderr_tail[-500:]}")
    if frame_progress is not None:
        frame_progress(total, total)
    return frames.rendered


def _map_font(size: int) -> Font:
    """The letters of everything on a map."""
    path = bundled_font_path("Outfit", "SemiBold")
    if path is None:
        raise FileNotFoundError("The font of the maps is missing")
    return title_font(path, size)


class _TitleBlock(NamedTuple):
    """A title's lines as they stand on a frame: from this height down, each this much lower."""

    lines: list[str]
    font: Font
    size: int
    top: int
    step: int


def _title_block(text: str, w: int, h: int, anchor: float | None = None) -> _TitleBlock:
    """`anchor` is the block's vertical centre as a share of the height; by default the lower
    quarter in landscape and the middle in portrait."""
    is_portrait = h > w
    fs = int(w * 0.12) if is_portrait else int(h * 0.09)
    # 6 % margin either side: a long compound name shrinks to stay inside it
    # instead of overflowing the frame edge (#1954).
    lines, font = fit_title_lines(
        text,
        ImageDraw.Draw(Image.new("RGBA", (1, 1))),
        base_size=fs,
        max_width=int(w * 0.88),
        min_size=max(10, int(w * _MIN_CARD_FONT_RATIO)),
        font_of=_map_font,
    )
    size = int(getattr(font, "size", fs))
    step = int(size * 1.2)
    if anchor is None:
        anchor = 0.5 if is_portrait else 0.75
    return _TitleBlock(lines, font, size, int(h * anchor) - step * len(lines) // 2, step)


def _over_the_title(text: str, w: int, h: int) -> tuple[float, float]:
    """The share of the frame's height a stop may use: above the title, with room for its name."""
    if not text:
        return 0.0, 1.0
    title = _title_block(text, w, h)
    top = (title.top - int(title.size * 0.8)) / h
    return _NAME_ROOM, max(_NAME_ROOM + 0.1, top - 0.04)


def _render_title_overlay(
    text: str,
    w: int,
    h: int,
    anchor: float | None = None,
    ink: MapInk = ON_PAPER,
) -> Image.Image | None:
    """Pre-render title text as an RGBA overlay: big, centered, straight on the map."""
    if not text:
        return None
    title = _title_block(text, w, h, anchor)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    rim = rim_of(title.size)
    for i, line in enumerate(title.lines):
        bbox = draw.textbbox((0, 0), line, font=title.font)
        at = (w - (bbox[2] - bbox[0])) // 2, title.top + i * title.step
        draw.text(at, line, fill=(*ink.around, 255), font=title.font, stroke_width=rim)
        draw.text(at, line, fill=(*ink.letters, 255), font=title.font)
    return img


@falls_back_to_software
def encode_map_frames(
    frames: Callable[[], Iterable[bytes]],
    size: tuple[int, int],
    seconds: float,
    fps: float,
    output_path: Path,
    encoding_plan: EncodingPlan | None,
) -> None:
    """A silent video of frames in eight-bit colours, in the film's own encoding."""
    from immich_memories.processing.ffmpeg_runner import write_frames_to_ffmpeg

    plan = encoding_plan or standalone_title_encoding_plan()
    cmd = [
        "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{size[0]}x{size[1]}", "-pix_fmt", "rgb24", "-r", str(fps), "-i", "-",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-vf", title_color_filter(plan), *title_encoder_args(plan),
        "-c:a", "aac", "-b:a", "128k", "-t", str(seconds),
        "-movflags", "+faststart", str(output_path),
    ]  # fmt: skip
    cmd = with_cpu_threads(apply_hardware_encode(cmd, pixel_format=plan.pixel_format))
    code, tail = write_frames_to_ffmpeg(cmd, frames())
    if code:
        raise EncodeFailed(f"Map FFmpeg failed: {tail[-2000:]}")


def _create_map_video(
    cfg: _FlyConfig,
    output_path: Path,
    beats: list[_Beat],
    fps: float,
    encoding_plan: EncodingPlan | None,
    frame_progress: FrameProgress | None = None,
) -> int:
    try:
        return _pipe_frames(cfg, output_path, beats, fps, encoding_plan, frame_progress)
    finally:
        logger.info("Map tiles: releasing %d cached downloads", len(tile_cache))
        tile_cache.release()
