"""A trip's opening flight and the moves from one stop to the next."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path

import numpy as np

from immich_memories.processing.encoding_plan import EncodingPlan
from immich_memories.processing.map_move_timing import MapMoveTiming
from immich_memories.processing.trip_opening import TripOpening
from immich_memories.route_map.ink import Pixels
from immich_memories.route_map.words import credit_lines, in_corner, quietest

from .map_colours import MapInk
from .map_drawing import Beat, FlyConfig, credit_of
from .map_flight import (
    ViewInterp,
    city_view_width,
    destination_overview,
    geo_to_screen,
    pick_interpolator,
    to_world,
    view_at,
)
from .map_frames import FrameProgress, create_map_video, encode_map_frames, ground_at
from .map_hops import gently
from .map_look import BLUE, ink_on
from .map_pins import CLEAR, QUIET, Box, Pin, by_weight, with_room
from .map_relief import Relief
from .map_tiles import tile_cache
from .map_title import over_the_title, render_title_overlay
from .map_way import Floats, MapWay
from .satellite_views import Camera, StillViews, clear_of, fading, title_on_a_band

logger = logging.getLogger(__name__)

_FROM_ABOVE = 6.0  # How much wider a view starts that has nowhere to come from
_MUCH_EMPTIER = 0.1  # So much more room on one side is where the words go
_AROUND_WAY = 1.45  # The whole of a trip fills about two thirds of the frame
# An opening with the whole way: the part of the flight after which the title goes and the point
# sets off.
_SETS_OFF = 0.85
# Long enough to read a title; then the map has the frame to itself.
_TITLE_SECONDS = 3.8
# A card's name sits in the lower third in either orientation, clear of the pin in the middle.
_CARD_LABEL_Y = 0.72
_TITLE_FADE_SECONDS = 0.5


def _pins_with_room(cfg: FlyConfig) -> list[Pin]:
    """The pins the landed view has room for, beside each other and the words, each from the
    point of the flight where nothing crosses it any more."""
    size = cfg.width, cfg.height
    views = []
    for progress in np.linspace(0.0, 1.0, 201).tolist():
        lat, lon, zoom = view_at(progress, cfg.interps, len(cfg.interps), cfg.width)
        views.append(
            (progress, [geo_to_screen(p.lat, p.lon, lat, lon, zoom, *size) for p in cfg.pins])
        )
    words = [
        *in_corner(cfg.totals, size, cfg.corner),
        *credit_lines(credit_of(cfg), size, cfg.corner),
    ]
    taken = [Box(*line.box) for line in words]
    return with_room(cfg.pins, views, taken, size, _way_at_rest(cfg))


def _way_at_rest(cfg: FlyConfig) -> Floats:
    """Where the way is on the landed view."""
    lat, lon, zoom = view_at(1.0, cfg.interps, len(cfg.interps), cfg.width)
    size = cfg.width, cfg.height
    places = [
        geo_to_screen(float(a), float(b), lat, lon, zoom, *size)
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


def _on_its_ground(cfg: FlyConfig) -> FlyConfig:
    """The map with an ink that reads on the ground it lands on, and its words in the best corner."""
    ground = np.asarray(ground_at(1.0, cfg))
    w, h = cfg.width, cfg.height
    way = _way_at_rest(cfg)
    at = way.astype(int)
    at = at[np.all((at >= 0) & (at < (w, h)), axis=1)]
    middle = ground[h // 3 : -h // 3, w // 3 : -w // 3]
    ink = ink_on(ground[at[:, 1], at[:, 0]] if len(at) > 20 else middle, BLUE)
    return replace(cfg, ink=ink, corner=quietest(cfg.totals, ground, way, ink, _empty_side(way, w)))


def _hills_under(cfg: FlyConfig, folder: Path | None, since: float = 0.0) -> FlyConfig:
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
    cfg = FlyConfig(interps=[lambda _: here], width=size[0], height=size[1])
    cfg = _on_its_ground(_hills_under(cfg, ground))
    return np.array(ground_at(1.0, cfg).convert("RGB")), credit_of(cfg), cfg.ink


def _opening_beats(
    opening: TripOpening, timing: MapMoveTiming, pace: Callable[[float], float], fps: float
) -> list[Beat]:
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
        beats.append(Beat(flown, pace(at - sets_off), max(0.0, title), min(1.0, max(0.0, told))))
    return beats


def _flight_to(
    stops: list[tuple[float, float]],
    leaves: tuple[float, float, float],
    title: str,
    size: tuple[int, int],
    way: MapWay | None,
) -> tuple[ViewInterp, float]:
    """The camera's flight to the first stop, or to all of the trip where its `way` is shown, and
    how wide the view is that it lands on."""
    if way is not None:
        around = destination_overview(stops + way.corners, *size, _AROUND_WAY)
        return pick_interpolator(leaves, around), around[2]
    # The stop and its name stand over the title.
    landing = destination_overview(stops, *size, free=over_the_title(title, *size))
    if math.dist(leaves[:2], landing[:2]) < landing[2] * 1e-6:
        # Nobody said where home is: down from above the only place.
        leaves = (*leaves[:2], leaves[2] * _FROM_ABOVE)
    return pick_interpolator(leaves, landing), landing[2]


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

    leaves = (*to_world(*departure), city_view_width(width, height))
    if not animated_background:
        views = _still_views(title_text, pins, (width, height), encoding_plan)
        landing = destination_overview(stops, width, height, free=clear_of(views.title))
        flown = timing.schedule(duration, fps)
        _stand_still(
            views,
            pick_interpolator(leaves, landing),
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
    cfg = FlyConfig(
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
    cfg.title_overlay = render_title_overlay(title_text, width, height, ink=cfg.ink)
    if way is not None and opening is not None:
        cfg.pins = _pins_with_room(cfg)
        travels = opening.seconds - opening.stands
        travels -= (travels - opening.travels) * _SETS_OFF
        beats = _opening_beats(opening, timing, lambda at: gently(at / travels), fps)
    else:
        title_in = max(1, round(_TITLE_FADE_SECONDS * fps))
        # The title rises with the take-off and stays: the hold is where it is read.
        beats = [
            Beat(flown, None, min(1.0, number / title_in))
            for number, flown in enumerate(timing.schedule(duration, fps))
        ]
    rendered = create_map_video(cfg, output_path, beats, fps, encoding_plan, frame_progress)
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
    w_card = city_view_width(width, height)
    start = (*to_world(*came_from), w_card)
    end = (*to_world(*destination), w_card)
    flight, pins = pick_interpolator(start, end), [Pin(lat=destination[0], lon=destination[1])]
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
    cfg = FlyConfig(
        interps=[flight],
        pins=pins,
        width=width,
        height=height,
        dest_zoom=math.log2(width / w_card),
        way=way,
    )
    tile_cache.release()
    cfg = _on_its_ground(_hills_under(cfg, ground))
    cfg.title_overlay = render_title_overlay(
        label, width, height, anchor=_CARD_LABEL_Y, ink=cfg.ink
    )
    beats = [
        Beat(flown, None, named)
        for flown, named in zip(
            timing.schedule(duration, fps), timing.label_alphas(duration, fps), strict=True
        )
    ]
    rendered = create_map_video(cfg, output_path, beats, fps, encoding_plan, frame_progress)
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
        return geo_to_screen(pin.lat, pin.lon, *camera, *size)

    hdr = bool(plan and plan.hdr)
    return StillViews(pins, title_on_a_band(words, size, hdr, anchor), size, hdr, on_screen)


def _stand_still(
    views: StillViews,
    way: ViewInterp,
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
            views.drawn(view_at(share, [way], 1, views.size[0]), titled=titled or share == 1.0)
            for share in (0.0, 0.5, 1.0)
        ]
    finally:
        tile_cache.release()
    frames = partial(fading, drawn, total, fps, lands)
    encode_map_frames(frames, views.size, total / fps, fps, output_path, plan)
    if frame_progress is not None:
        frame_progress(total, total)
    logger.info("Map in still views: %d frames (3 rendered)", total)
