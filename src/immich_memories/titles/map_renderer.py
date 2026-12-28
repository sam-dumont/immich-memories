"""A map's title, fitted to its frame and laid over it."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from immich_memories.titles.line_breaking import wrap_lines


def _wrap_text(
    text: str,
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_w: int,
    max_lines: int,
) -> list[str]:
    """Word-wrap text to fit within max_w pixels, a place on its own line above its country.

    A title of several parts ("Crete, Greece · Two weeks") breaks between them first.
    """
    if "," in text and " · " not in text:
        parts = [p.strip() for p in text.split(",", 1)]
        if all(draw.textbbox((0, 0), p, font=font)[2] <= max_w for p in parts):
            return parts
    return wrap_lines(text, font, max_w, max_lines=max_lines)


# A long place name ("Saint-Jean-Cap-Ferrat", a Greek compound, a CJK string)
# can still be one unbroken token after wrapping: the floor it shrinks down to.
_MIN_CARD_FONT_PX = 18
# Below this fraction of the base size, break long hyphenated words at a
# hyphen instead of shrinking further — it reads better than a tiny font.
_HYPHEN_BREAK_FACTOR = 0.75


def fit_title_lines(
    text: str,
    draw: ImageDraw.ImageDraw,
    base_size: int,
    max_width: int,
    font_of: Callable[[int], ImageFont.FreeTypeFont | ImageFont.ImageFont],
    min_size: int = _MIN_CARD_FONT_PX,
    max_lines: int = 2,
) -> tuple[list[str], ImageFont.FreeTypeFont | ImageFont.ImageFont]:
    """Wrap a title at spaces/the first comma, then shrink until it fully fits.

    `_wrap_text` only breaks on spaces or a comma, so one word wider than
    `max_width` — a long compound place name — stays whole and overflows a
    fixed-size card. The fit check always re-wraps the full text at the
    current size: a line count or width that only looks right on a slice of
    the lines dropped words silently, so both must hold on the whole
    wrapped result. Below `_HYPHEN_BREAK_FACTOR` of `base_size`, a line still
    too wide also gets broken at a hyphen before shrinking further. Widths
    are measured with the actual font via `textbbox` so CJK, Greek and
    Cyrillic names shrink by their real width, not a Latin-average guess.

    `min_size` is a floor. Below it, this stops shrinking; if the text still
    does not fit in `max_lines`, the overflow is folded into the last line
    with an ellipsis — truncated visibly, never dropped without a trace.
    """
    size = base_size
    hyphen_threshold = int(base_size * _HYPHEN_BREAK_FACTOR)
    font = font_of(size)
    lines = _wrap_text(text, draw, font, max_width, max_lines)
    while True:
        font = font_of(size)
        lines = _wrap_text(text, draw, font, max_width, max_lines)
        if size <= hyphen_threshold:
            lines = _break_hyphenated_lines(lines, draw, font, max_width)
        widths = [draw.textbbox((0, 0), line, font=font)[2] for line in lines]
        fits = len(lines) <= max_lines and (not widths or max(widths) <= max_width)
        if fits or size <= min_size:
            break
        size = max(min_size, int(size * 0.92))
    if len(lines) > max_lines:
        lines = _truncate_with_ellipsis(lines, draw, font, max_width, max_lines)
    return [_strip_trailing_comma(line) for line in lines], font


def _break_hyphenated_lines(
    lines: list[str],
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    """Break any line still too wide at a hyphen, keeping the hyphen on the first part."""
    result: list[str] = []
    for line in lines:
        width = draw.textbbox((0, 0), line, font=font)[2]
        if width <= max_width or "-" not in line:
            result.append(line)
        else:
            result.extend(_hyphen_wrap(line, draw, font, max_width))
    return result


def _hyphen_wrap(
    word: str,
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_w: int,
) -> list[str]:
    """Split a hyphenated word into the widest chunks that fit, keeping each hyphen."""
    parts = word.split("-")
    chunks: list[str] = []
    current = parts[0]
    for part in parts[1:]:
        candidate = f"{current}-{part}"
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_w:
            current = candidate
        else:
            chunks.append(f"{current}-")
            current = part
    chunks.append(current)
    return chunks


def _truncate_with_ellipsis(
    lines: list[str],
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    max_lines: int,
) -> list[str]:
    """Fold everything past `max_lines` into the last line, marked with an ellipsis.

    Only reached at the font floor: shrinking further would make the label
    illegible, so instead of silently losing the rest of the name, the cut
    is made visible.
    """
    kept = lines[:max_lines].copy()
    remainder = " ".join(lines[max_lines:])
    last = f"{kept[-1]} {remainder}".strip()
    while last and draw.textbbox((0, 0), f"{last}…", font=font)[2] > max_width:
        last = last[:-1].rstrip()
    kept[-1] = f"{last}…" if last else "…"
    return kept


def _strip_trailing_comma(line: str) -> str:
    """Drop a comma left dangling at a wrapped line's end — it reads as unfinished."""
    return line.removesuffix(",")


def overlay_composite(frame: Image.Image, ov: Image.Image, alpha: float) -> Image.Image:
    """Composite RGBA overlay onto RGB frame with given opacity."""
    if alpha >= 0.99:
        return Image.alpha_composite(frame.convert("RGBA"), ov).convert("RGB")
    arr = np.array(ov.copy())
    arr[:, :, 3] = (arr[:, :, 3].astype(np.float32) * alpha).astype(np.uint8)
    return Image.alpha_composite(
        frame.convert("RGBA"),
        Image.fromarray(arr, "RGBA"),
    ).convert("RGB")
