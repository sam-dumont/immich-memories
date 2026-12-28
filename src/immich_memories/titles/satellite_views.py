"""A map for a film whose title backgrounds stand still: three satellite views instead of a flight.

Where the way starts, half of it and where it ends, joined by short fades. The land is drawn
small and enlarged, so a map costs seconds without a graphics chip. Pins and words keep the
film's full resolution. This look is its own, apart from the paper maps that fly.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw

from .colors import ceil_rgb_for_hdr
from .font_chain import title_font
from .fonts import bundled_font_path
from .map_colours import NO_TILES_GROUND, SATELLITE_PIN
from .map_pins import MIN_PIN_LABEL_RATIO, PIN_LABEL_SHARE, Font, Pin
from .map_renderer import fit_title_lines, overlay_composite
from .map_tiles import SATELLITE_URL, CachedStaticMap
from .text_layout import shrink_to_width

logger = logging.getLogger(__name__)

# (lat, lon, zoom)
Camera = tuple[float, float, float]
# The short side of the land before it is enlarged.
_LAND_PIXELS = 360
_FADE_SECONDS = 0.5
_WHITE = (255, 255, 255)
# Of the frame's height, over a stop that stands above a title.
_NAME_ROOM = 0.12
_MIN_TITLE_RATIO = 18 / 1080


@dataclass(frozen=True)
class StillViews:
    """What stands on the land, and how it is seen."""

    pins: Sequence[Pin]
    title: Image.Image | None
    size: tuple[int, int]
    hdr: bool
    # Where a place is on the frame, for a camera.
    on_screen: Callable[[Pin, Camera], tuple[float, float]]

    def drawn(self, camera: Camera, *, titled: bool) -> Image.Image:
        frame = self._with_pins(_land(camera, self.size), camera)
        if titled and self.title is not None:
            frame = overlay_composite(frame, self.title, 1.0)
        return frame

    def _with_pins(self, land: Image.Image, camera: Camera) -> Image.Image:
        if not self.pins:
            return land
        overlay = Image.new("RGBA", self.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        for pin in self.pins:
            x, y = self.on_screen(pin, camera)
            self._draw_pin(draw, pin.name, int(x), int(y))
        return Image.alpha_composite(land.convert("RGBA"), overlay).convert("RGB")

    def _draw_pin(self, draw: ImageDraw.ImageDraw, name: str | None, x: int, y: int) -> None:
        w, h = self.size
        heart = max(6, int(min(w, h) * 0.012))
        rim, margin = heart + 3, heart * 3
        if not (-margin <= x <= w + margin and -margin <= y <= h + margin):
            return
        white = _white(self.hdr)
        draw.ellipse((x - rim, y - rim, x + rim, y + rim), fill=(*white, 200))
        draw.ellipse((x - heart, y - heart, x + heart, y + heart), fill=(*SATELLITE_PIN, 230))
        if not name:
            return
        aside = int(w * 0.02)
        font, wide = _name_font(
            name,
            max(12, int(min(w, h) * PIN_LABEL_SHARE)),
            w - 2 * aside,
            max(6, int(w * MIN_PIN_LABEL_RATIO)),
        )
        left = max(aside, min(w - aside - wide, x - wide // 2))
        top = max(int(h * 0.02), y - rim - int(getattr(font, "size", 14)) - 6)
        # A dark outline keeps the name readable over snow, sea or city alike.
        draw.text(
            (left, top),
            name,
            fill=(*white, 220),
            font=font,
            stroke_width=max(1, int(min(w, h) * 0.003)),
            stroke_fill=(0, 0, 0, 200),
        )


def fading(views: Sequence[Image.Image], total: int, fps: float, lands: int) -> Iterator[bytes]:
    """The frames of three views, the last one standing from frame `lands` on."""
    # The same bytes for as long as a view stands: only the fades make new frames.
    raw = [view.tobytes() for view in views]
    arrival = max(1 / fps, lands / fps)
    fade, leaves = min(_FADE_SECONDS, arrival / 4), arrival / 3
    for number in range(total):
        t = number / fps
        if t < leaves:
            yield raw[0]
        elif t < leaves + fade:
            yield Image.blend(views[0], views[1], (t - leaves) / fade).tobytes()
        elif t < arrival - fade:
            yield raw[1]
        elif t < arrival:
            yield Image.blend(views[1], views[2], (t - arrival + fade) / fade).tobytes()
        else:
            yield raw[2]


def title_on_a_band(
    text: str, size: tuple[int, int], hdr: bool, anchor: float | None = None
) -> Image.Image | None:
    """White letters on a soft dark band. `anchor` is the middle of the block as a share of the
    height; by default the lower quarter in landscape and the middle in portrait."""
    if not text:
        return None
    w, h = size
    upright = h > w
    band = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(band)
    wanted = int(w * 0.12) if upright else int(h * 0.09)
    lines, font = fit_title_lines(
        text,
        draw,
        base_size=wanted,
        max_width=int(w * 0.88),
        min_size=max(10, int(w * _MIN_TITLE_RATIO)),
        font_of=_letters,
    )
    letters = getattr(font, "size", wanted)
    step, room = int(letters * 1.2), int(letters * 0.8)
    if anchor is None:
        anchor = 0.5 if upright else 0.75
    high = step * len(lines)
    top = int(h * anchor) - high // 2
    _darken(draw, top - room, high + 2 * room, size)
    for number, line in enumerate(lines):
        left, _, right, _ = draw.textbbox((0, 0), line, font=font)
        x, y = (w - (right - left)) // 2, top + number * step
        draw.text((x + 2, y + 2), line, fill=(0, 0, 0, 130), font=font)
        draw.text((x, y), line, fill=(*_white(hdr), 240), font=font)
    return band


def clear_of(title: Image.Image | None) -> tuple[float, float]:
    """The share of the frame's height the stops may use: above the title's band, with room over
    each pin for its name. Without a title, the whole frame."""
    drawn = title and title.getchannel("A").getbbox()
    if not title or not drawn:
        return 0.0, 1.0
    return _NAME_ROOM, max(_NAME_ROOM + 0.1, drawn[1] / title.height - 0.04)


def _darken(draw: ImageDraw.ImageDraw, top: int, high: int, size: tuple[int, int]) -> None:
    middle, half = top + high // 2, high // 2
    for off in range(-half, half + 1):
        if 0 <= middle + off < size[1]:
            dark = int(100 * (1 - (abs(off) / max(1, half)) ** 2))
            draw.line([(0, middle + off), (size[0], middle + off)], fill=(0, 0, 0, dark))


def _land(camera: Camera, size: tuple[int, int]) -> Image.Image:
    lat, lon, zoom = camera
    share = min(1.0, _LAND_PIXELS / min(size))
    w, h = (round(side * share) for side in size)
    # A smaller picture needs a lower zoom to show the same land.
    zoom += math.log2(w / size[0])
    level = max(1, min(19, math.ceil(zoom)))
    larger = 2.0 ** (level - zoom)
    tiles = CachedStaticMap(
        math.ceil(w * larger), math.ceil(h * larger), url_template=SATELLITE_URL
    )
    try:
        land = tiles.render(zoom=level, center=[lon, lat])
    except Exception as error:  # noqa: BLE001
        # WHY so broad: the tiles come through a third-party HTTP client and a decoder. One plain
        # view beats a dead render. No coordinates in the line: warnings travel into reports.
        logger.warning("Tile fetch failed at zoom %d: %s", level, type(error).__name__)
        land = Image.new("RGB", (tiles.width, tiles.height), NO_TILES_GROUND)
    if land.size != (w, h):
        land = land.resize((w, h), Image.Resampling.LANCZOS)
    return land.resize(size, Image.Resampling.BILINEAR)


def _white(hdr: bool) -> tuple[int, int, int]:
    return ceil_rgb_for_hdr(_WHITE) if hdr else _WHITE


def _letters(size: int) -> Font:
    path = bundled_font_path("Montserrat", "Bold")
    if path is None:
        raise FileNotFoundError("The font of the maps is missing")
    return title_font(path, size, bold=True)


@lru_cache(maxsize=256)
def _name_font(name: str, base_size: int, max_width: int, min_size: int) -> tuple[Font, int]:
    """The largest font a name fits its width in, and how wide it is: a name never wraps."""

    def wide(size: int) -> int:
        return int(_letters(size).getbbox(name)[2])

    size = shrink_to_width(wide, base_size, max_width, min_size)
    return _letters(size), wide(size)
