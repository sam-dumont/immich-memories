"""Animated satellite map fly-over — van Wijk smooth zoom (d3.interpolateZoom)."""

from __future__ import annotations

import contextlib
import logging
import math
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from itertools import starmap
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw

from immich_memories.processing.encoding_plan import EncodingPlan
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.hardware_encode import apply_hardware_encode
from immich_memories.processing.map_move_timing import MapMoveTiming
from immich_memories.route_map.ink import Pixels, rim_of
from immich_memories.route_map.words import credit_lines, write
from immich_memories.titles.ffmpeg_pipe import StderrDrain

from .encoding import standalone_title_encoding_plan, title_color_filter, title_encoder_args
from .font_chain import title_font
from .fonts import bundled_font_path
from .map_colours import MapInk
from .map_look import BLUE, ON_PAPER, ink_on
from .map_paper import on_paper
from .map_pins import Font, Pin, draw_spots, spot_of
from .map_relief import Relief
from .map_renderer import fit_title_lines, overlay_composite
from .map_tiles import PICTURE_CREDIT, SATELLITE_URL, CachedStaticMap, TilePrefetcher, tile_cache
from .map_view import seen_from_above, tiles_of_view
from .satellite_views import Camera, StillViews, clear_of, fading, title_on_a_band

logger = logging.getLogger(__name__)

_CITY_ZOOM = 14  # Reference framing at 1080p; more pixels need a higher tile zoom.
_MAX_TILE_ZOOM = 19
_MIN_ZOOM_FLOOR = 3  # Never zoom out past this
_AROUND_PINS = 1.5  # Room around the stops of a view; 2 leaves them lost in it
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
    relief: Relief | None = None
    # The same for all of the flight, coarser: what it flies over before it comes down.
    below: Relief | None = None


class _Beat(NamedTuple):
    """A frame of a map: how far the flight is, and how much shows of the title."""

    flight: float
    title: float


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


def _draw_pins(frame: Pixels, cam_lat: float, cam_lon: float, zoom: float, cfg: _FlyConfig) -> None:
    """The places and their names, near the landing's zoom."""
    alpha = max(0.0, min(1.0, (zoom - cfg.dest_zoom + 2.5) / 2.5))
    if not cfg.pins or alpha < 0.05:
        return
    size = cfg.width, cfg.height
    at = (_geo_to_screen(pin.lat, pin.lon, cam_lat, cam_lon, zoom, *size) for pin in cfg.pins)
    spots = [(spot_of(pin, spot, size), alpha) for pin, spot in zip(cfg.pins, at, strict=True)]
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
    """A frame: the places the map has come to, the credit and the title."""
    pixels = np.array(ground.convert("RGB"))
    _draw_pins(pixels, *_view_at(beat.flight, cfg.interps, len(cfg.interps), cfg.width), cfg)
    credit = credit_lines(_credit_of(cfg), (cfg.width, cfg.height))
    write(pixels, [(line, 1.0) for line in credit], cfg.ink)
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


def _on_its_ground(cfg: _FlyConfig) -> _FlyConfig:
    """The map with its ink, which has to read on the ground it lands on."""
    ground, w, h = np.asarray(_ground_at(1.0, cfg)), cfg.width, cfg.height
    return replace(cfg, ink=ink_on(ground[h // 3 : -h // 3, w // 3 : -w // 3], BLUE))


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
    ground: Path | None = None,
) -> Path:
    """Fly from home to the first trip stop, then hold close on it with the trip title.

    Van Wijk smooth zoom for a long flight, a pan for a short one, eased by the
    map-move schedule so the last `timing.hold_seconds` sit still on the first
    stop with the trip title up. Later stops arrive with their own location cards.
    `ground` is the folder of the heights and the land cover, None when nobody may be
    asked for them. Without `animated_background` three still satellite views stand in the
    flight's place, and only their tiles are asked for.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    timing = timing or MapMoveTiming()
    logger.info("Map fly: %d stops (%.1fs, %dx%d)", len(destinations), duration, width, height)

    stops = destinations[:1]
    # Only named stops get a pin: an unlabelled dot tells the viewer nothing.
    pins = [
        Pin(*stop, name) for stop, name in zip(stops, destination_names or [], strict=False) if name
    ]

    leaves = (*_to_world(*departure), _city_view_width(width, height))
    if not animated_background:
        views = _still_views(title_text, pins, (width, height), encoding_plan)
        landing = _destination_overview(stops, width, height, free=clear_of(views.title))
        way = _pick_interpolator(leaves, landing)
        flown = timing.schedule(duration, fps)
        _stand_still(views, way, flown, fps, output_path, encoding_plan, titled=True)
        if frame_progress is not None:
            frame_progress(len(flown), len(flown))
        return output_path
    # The stop and its name stand over the title.
    landing = _destination_overview(
        stops, width, height, free=_over_the_title(title_text, width, height)
    )
    interp = _pick_interpolator(leaves, landing)
    cfg = _FlyConfig(
        interps=[interp],
        pins=pins,
        width=width,
        height=height,
        dest_zoom=math.log2(width / landing[2]),
    )
    tile_cache.release()
    # Home may be a continent away: the hills are those of the trip.
    cfg = _on_its_ground(_hills_under(cfg, ground, 1.0))
    cfg.title_overlay = _render_title_overlay(title_text, width, height, ink=cfg.ink)
    title_in = max(1, round(_TITLE_FADE_SECONDS * fps))
    # The title rises with the take-off and stays: the hold is where it is read.
    beats = [
        _Beat(flown, min(1.0, number / title_in))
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
    ground: Path | None = None,
) -> Path:
    """A location card: fly from the last place to this one, then hold on it with its name.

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
    way, pins = _pick_interpolator(start, end), [Pin(lat=destination[0], lon=destination[1])]
    if not animated_background:
        views = _still_views(label, pins, (width, height), encoding_plan, anchor=_CARD_LABEL_Y)
        flown = timing.schedule(duration, fps)
        _stand_still(views, way, flown, fps, output_path, encoding_plan, titled=False)
        if frame_progress is not None:
            frame_progress(len(flown), len(flown))
        return output_path
    cfg = _FlyConfig(
        interps=[way],
        pins=pins,
        width=width,
        height=height,
        dest_zoom=math.log2(width / w_card),
    )
    tile_cache.release()
    cfg = _on_its_ground(_hills_under(cfg, ground))
    cfg.title_overlay = _render_title_overlay(
        label, width, height, anchor=_CARD_LABEL_Y, ink=cfg.ink
    )
    beats = list(
        starmap(
            _Beat,
            zip(timing.schedule(duration, fps), timing.label_alphas(duration, fps), strict=True),
        )
    )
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
    frames = fading(drawn, total, fps, lands)
    encode_map_frames(frames, views.size, total / fps, fps, output_path, plan)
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


def _fetch_coming_views(
    prefetch: TilePrefetcher, cfg: _FlyConfig, progress: list[float], i: int
) -> None:
    """Queue the tiles of the next distinct views after frame ``i`` while it renders."""
    if i and progress[i] == progress[i - 1]:
        return  # a held frame: the views ahead were queued when the hold began
    last, queued = progress[i], 0
    for t in progress[i + 1 :]:
        if queued == _LOOKAHEAD_VIEWS:
            return
        if t != last:
            lat, lon, z = _view_at(t, cfg.interps, len(cfg.interps), cfg.width)
            prefetch.ahead(tiles_of_view(lat, lon, z, cfg.width, cfg.height))
            last, queued = t, queued + 1


class _CardFrames:
    """A card's frames as raw RGB, each view of the land and each frame made once.

    While the camera stands still the land is the same, and a frame like the one before is the
    same bytes, so a still hold costs one render.
    """

    def __init__(self, cfg: _FlyConfig) -> None:
        self._cfg = cfg
        self._land: tuple[float, Image.Image] | None = None
        self._last: tuple[_Beat, bytes] | None = None
        self.rendered = 0

    def at(self, beat: _Beat) -> bytes:
        if self._land is None or self._land[0] != beat.flight:
            self._land = (beat.flight, _ground_at(beat.flight, self._cfg))
            self.rendered += 1
        if self._last is None or self._last[0] != beat:
            self._last = (beat, _drawn_on(self._land[1], beat, self._cfg).tobytes())
        return self._last[1]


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

    frames = _CardFrames(cfg)
    prefetch = TilePrefetcher(CachedStaticMap(1, 1, url_template=SATELLITE_URL))
    with prefetch, contextlib.suppress(BrokenPipeError):
        flights = [beat.flight for beat in beats]
        for i, beat in enumerate(beats):
            _fetch_coming_views(prefetch, cfg, flights, i)
            proc.stdin.write(frames.at(beat))
            if i % 30 == 0:
                logger.info("Map fly %d/%d (%d tiles)", i, total, len(tile_cache))
            if frame_progress is not None and (i + 1) % _FRAME_REPORT_EVERY == 0:
                frame_progress(i + 1, total)

    proc.stdin.close()
    proc.wait()
    stderr_tail = stderr_drain.stop()
    if proc.returncode != 0:
        raise RuntimeError(f"Map fly FFmpeg failed: {stderr_tail[-500:]}")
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


def encode_map_frames(
    frames: Iterable[bytes],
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
    code, tail = write_frames_to_ffmpeg(cmd, frames)
    if code:
        raise RuntimeError(f"Map FFmpeg failed: {tail[-2000:]}")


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
