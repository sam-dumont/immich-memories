"""One size of letters for all the month cards of a film."""

from __future__ import annotations

from .font_chain import title_font
from .fonts import FontWeight, get_font_path
from .safe_zones import safe_text_width
from .text_builder import generate_month_divider_text


def month_letters(
    size: tuple[int, int],
    font_family: str,
    year: int | None,
    locale: str,
    *,
    wanted: float,
    on_gpu: bool,
) -> float:
    """The title size at which the longest month still fits the width, `wanted` at most.

    Each card made its own words fit, so in an upright film "May" stood in letters far larger
    than "September". The size is a share of what the renderer counts it from: the frame's
    shorter side on a graphics chip, its height otherwise.
    """
    width, height = size
    base = min(size) if on_gpu else height
    # The graphics chip draws every title in this family.
    family = "Montserrat" if on_gpu else font_family
    weights: tuple[FontWeight, ...] = ("Bold", "SemiBold", "Medium") if on_gpu else ("Medium",)
    face = next((path for w in weights if (path := get_font_path(family, w))), None)
    if face is None:
        return wanted
    months = [
        generate_month_divider_text(month, year=year, locale=locale) for month in range(1, 13)
    ]
    room = safe_text_width(width, height)

    def fits(pixels: int) -> bool:
        font = title_font(face, pixels, bold=on_gpu)
        boxes = [font.getbbox(text) for text in months]
        return max(box[2] - box[0] for box in boxes) <= room

    # Letter widths are rounded to whole pixels, so a size worked out by proportion can be
    # a few pixels too wide: try the real sizes.
    largest = int(base * wanted)
    if fits(largest):
        return wanted
    pixels = next((size for size in range(largest - 1, 20, -1) if fits(size)), 20)
    return (pixels + 0.5) / base
