"""Web Mercator coordinates, framing and the camera path between two places."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from itertools import starmap

logger = logging.getLogger(__name__)

_CITY_ZOOM = 14  # Reference framing at 1080p; more pixels need a higher tile zoom.
_MAX_TILE_ZOOM = 19
_MIN_ZOOM_FLOOR = 3  # Never zoom out past this
_AROUND_PINS = 1.5  # Room around the stops of a view; 2 leaves them lost in it
_RHO = math.sqrt(2)  # Zoom/pan trade-off (d3 default)

ViewInterp = Callable[[float], tuple[float, float, float]]


# -- Web Mercator (zoom-0 pixel space, 256 px = world) ---------------------


def to_world(lat: float, lon: float) -> tuple[float, float]:
    """(lat, lon) → zoom-0 pixel coords."""
    x = (lon + 180.0) / 360.0 * 256.0
    lat_r = math.radians(max(-85.0, min(85.0, lat)))
    y = (1.0 - math.log(math.tan(lat_r) + 1.0 / math.cos(lat_r)) / math.pi) / 2.0 * 256.0
    return x, y


def to_latlon(wx: float, wy: float) -> tuple[float, float]:
    """Zoom-0 pixel coords → (lat, lon)."""
    lon = wx / 256.0 * 360.0 - 180.0
    n = math.pi - 2.0 * math.pi * wy / 256.0
    return math.degrees(math.atan(math.sinh(n))), lon


def geo_to_screen(
    pin_lat: float,
    pin_lon: float,
    cam_lat: float,
    cam_lon: float,
    zoom: float,
    w: int,
    h: int,
) -> tuple[float, float]:
    """(lat, lon) → where on the screen, given the camera state."""
    pw, py_w = to_world(pin_lat, pin_lon)
    cw, cy_w = to_world(cam_lat, cam_lon)
    scale = 2.0**zoom
    return w / 2 + (pw - cw) * scale, h / 2 + (py_w - cy_w) * scale


def van_wijk(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    rho: float = _RHO,
) -> ViewInterp:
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


def linear_pan(p0: tuple[float, float, float], p1: tuple[float, float, float]) -> ViewInterp:
    """Straight pan at fixed zoom for short distances."""
    ux0, uy0, w0 = p0
    ux1, uy1, _ = p1
    w_use = max(w0, p1[2])  # wider viewport so both points stay visible

    # No easing here: every caller hands in progress the map-move schedule already eased.
    def _pan(t: float) -> tuple[float, float, float]:
        return ux0 + t * (ux1 - ux0), uy0 + t * (uy1 - uy0), w_use

    return _pan


def pick_interpolator(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
) -> ViewInterp:
    """Pull back for a route that does not fit the close endpoint view; otherwise pan."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    d = math.sqrt(dx * dx + dy * dy)
    if d * 1.5 <= min(p0[2], p1[2]):
        logger.info("Short hop — linear pan within the city view")
        return linear_pan(p0, p1)
    return van_wijk(p0, p1)


def city_view_width(width: int, height: int) -> float:
    """Keep the short side's geographic span, including when the film is portrait."""
    return 1080.0 / 2**_CITY_ZOOM * width / min(width, height)


def destination_overview(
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
    worlds = list(starmap(to_world, destinations))
    wxs, wys = [v[0] for v in worlds], [v[1] for v in worlds]
    cx = (max(wxs) + min(wxs)) / 2
    cy = (max(wys) + min(wys)) / 2
    span_x = (max(wxs) - min(wxs)) if len(wxs) > 1 else 0.0
    span_y = (max(wys) - min(wys)) if len(wys) > 1 else 0.0
    top, bottom = free
    w_overview = max(span_x * padding, span_y * (width / height) * padding / (bottom - top))
    # Clamp: min zoom _CITY_ZOOM (close), max zoom _MIN_ZOOM_FLOOR (world)
    w_overview = max(
        city_view_width(width, height), min(width / (2.0**_MIN_ZOOM_FLOOR), w_overview)
    )
    # Screen y grows with world y, so moving the camera south lifts the stops up the frame.
    visible_h = w_overview * height / width
    return cx, cy + (0.5 - (top + bottom) / 2) * visible_h, w_overview


def view_at(
    t: float,
    interps: list[ViewInterp],
    n: int,
    w: int,
) -> tuple[float, float, float]:
    """Get (lat, lon, zoom) at animation time t ∈ [0, 1]."""
    seg_t = t * n
    idx = min(int(seg_t), n - 1)
    local = max(0.0, min(1.0, seg_t - idx))

    wx, wy, vw = interps[idx](local)
    lat, lon = to_latlon(wx, wy)
    zoom = math.log2(w / vw) if vw > 0 else float(_CITY_ZOOM)
    return lat, lon, max(float(_MIN_ZOOM_FLOOR), min(float(_MAX_TILE_ZOOM), zoom))
