"""Fit the title to a map and leave room for the stops above it."""

from __future__ import annotations

from typing import NamedTuple

from PIL import Image, ImageDraw

from immich_memories.route_map.ink import rim_of

from .font_chain import title_font
from .fonts import bundled_font_path
from .map_colours import MapInk
from .map_look import ON_PAPER
from .map_pins import Font
from .map_renderer import fit_title_lines

# Of the frame's height, over a stop that stands above a title.
_NAME_ROOM = 0.12
# Font floor as a fraction of frame width: 18px at a 1080-wide frame, so a 4K render does not
# stop shrinking at a 1080p-sized minimum.
_MIN_CARD_FONT_RATIO = 18 / 1080


def map_font(size: int) -> Font:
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
        font_of=map_font,
    )
    size = int(getattr(font, "size", fs))
    step = int(size * 1.2)
    if anchor is None:
        anchor = 0.5 if is_portrait else 0.75
    return _TitleBlock(lines, font, size, int(h * anchor) - step * len(lines) // 2, step)


def over_the_title(text: str, w: int, h: int) -> tuple[float, float]:
    """The share of the frame's height a stop may use: above the title, with room for its name."""
    if not text:
        return 0.0, 1.0
    title = _title_block(text, w, h)
    top = (title.top - int(title.size * 0.8)) / h
    return _NAME_ROOM, max(_NAME_ROOM + 0.1, top - 0.04)


def render_title_overlay(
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
