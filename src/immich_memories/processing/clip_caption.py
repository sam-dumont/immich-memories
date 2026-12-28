"""The per-clip date caption: what it says and how it is drawn.

Kept apart from the assembler because none of it depends on decoding — it is
text and geometry, and it is worth testing without spinning up FFmpeg.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from babel import Locale
from babel.dates import format_date, format_skeleton

from immich_memories.i18n import film_babel_locale, written_day
from immich_memories.processing.caption_image import (
    CaptionStyle,
    needs_image,
    render_caption,
    text_width,
)
from immich_memories.processing.ffmpeg_runner import filter_path
from immich_memories.processing.join_policy import edge_frames
from immich_memories.titles.letter_case import display_upper
from immich_memories.titles.text_layout import shrink_to_width

logger = logging.getLogger(__name__)

# Caption metrics as a share of the frame's short side, so the date reads the
# same on a 4K memory and a 720p one. Captions provide quiet context;
# title cards carry the large typography.
_FONT_RATIO = 0.0444
_MARGIN_RATIO = 0.055
# How tall the captions' capital letters are, as a share of the caption size.
_CAPITAL_RATIO = 0.72
# How far a long place caption may shrink before it is shortened instead: below
# this share of the caption size it stops reading as the date's companion line.
_MIN_PLACE_SCALE = 0.6

# 0xBF is 75% of full range: HLG graphics white. Measured, plain white@0.85
# draws at 872/1023 in a 10-bit pipe, which glares above the picture's own
# diffuse white; this lands at 721.
_HDR_COLOUR = "0xBFBFBF"
_SDR_COLOUR = "white"
_HDR_RGB = (0xBF, 0xBF, 0xBF)
_SDR_RGB = (0xFF, 0xFF, 0xFF)


@dataclass(frozen=True)
class ClipCaption:
    """What one clip shows: a place (left) and a date (right), either empty.

    A shared slot's caption is `stacked`: one block for the whole slot, the place
    over the date in the date's corner, so neither line reads as one cell's.
    """

    place: str = ""
    date: str = ""
    stacked: bool = False

    def __bool__(self) -> bool:
        return bool(self.place or self.date)


def captions_for_timeline(
    clips: list[Any], *, place: bool = False, locale_code: str = "en"
) -> list[ClipCaption]:
    """Captions for a clip sequence, with dates and places independently deduplicated.

    The interesting information in a place caption is the CHANGE of place, so
    it appears when it differs from the last known place and stays silent while
    the location holds. A clip without EXIF place does not reset the run —
    gaps are common inside one event, and repeating "Nice, France" after every
    gap would caption almost every clip.

    After a passage of undated shots the day is written again, even if it is the last one written.
    """
    dates = [None if _says_no(clip, "undated") else _parsed_date(clip) for clip in clips]
    known = [d for d in dates if d is not None]
    # The span of the CONTENT is the period the viewer already knows: a video
    # of one August needs no "Aug 2025" on every clip, only the day.
    same_month = bool(known) and len({(d.year, d.month) for d in known}) == 1
    same_year = bool(known) and len({d.year for d in known}) == 1

    captions: list[ClipCaption] = []
    last_place: str | None = None
    last_date: date | None = None
    for clip, taken in zip(clips, dates, strict=True):
        shown_place = ""
        if place and not _says_no(clip, "unplaced"):
            where, identity = _place_of(clip)
            if where is not None and identity != last_place:
                shown_place = str(where)
                last_place = identity
        captions.append(
            ClipCaption(
                place=shown_place,
                date=_worded(taken, same_month, same_year, locale_code)
                if taken != last_date
                else "",
                stacked=bool(getattr(clip, "cells", ())),
            )
        )
        if taken is not None:
            last_date = taken
        elif getattr(clip, "undated", False):
            last_date = None
    return captions


def _says_no(clip: Any, word: str) -> bool:
    """Whether the film's plan keeps the day ("undated") or place ("unplaced") off this clip."""
    return getattr(clip, "extra", False) or getattr(clip, word, False)


def _place_of(clip: Any) -> tuple[str | None, str | None]:
    """The place to show for a clip, and the one that says whether it changed."""
    where = getattr(clip, "caption_location_name", None)
    if where is None:
        where = getattr(clip, "location_name", None)
    # Display text can lose its country after the first caption. Compare the
    # original place identity so "Nice, France" -> "Nice" is not a city change.
    return where, getattr(clip, "location_name", None) or where


# Scripts that write a date without spaces, weekday after the day ("14日木曜日").
_CJK = frozenset({"ja", "zh-Hans", "ko"})


def _worded(taken: date | None, same_month: bool, same_year: bool, locale_code: str) -> str:
    """The date the way the film's language writes it (CLDR), from the day up to what is new."""
    if taken is None:
        return ""
    if same_month:
        where = film_babel_locale(locale_code)
        if locale_code in _CJK:
            return _plain_spaces(format_skeleton("EEEEd", taken, locale=where))
        return _weekday_and_day(taken, where)
    return written_day(taken, locale_code, year=not same_year)


def _weekday_and_day(taken: date, where: Locale) -> str:
    """ "Sunday 10", "Sonntag, 10.": CLDR's order for the two, with the weekday written out."""
    pattern = where.datetime_skeletons["Ed"].pattern
    # CLDR's pattern abbreviates the weekday ("So., 10."); the caption has always written it out.
    pattern = re.sub(r"E+", "EEEE", re.sub(r"c+", "cccc", pattern))
    worded = _plain_spaces(format_date(taken, format=pattern, locale=where))
    return worded[:1].upper() + worded[1:]


def _plain_spaces(text: str) -> str:
    # WHY: CLDR puts no-break spaces in dates ("2025\u202fг."); the caption
    # face has no glyph for them, and a caption never wraps anyway.
    return text.replace("\u202f", " ").replace("\xa0", " ")


def _parsed_date(clip: Any) -> date | None:
    raw = getattr(clip, "date", None)
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def _escape(text: str) -> str:
    """Escape for drawtext, which parses its own options out of the value.

    A raw colon does not merely look wrong, it fails the filter graph. Backslash
    goes first, or it would double-escape everything added after it.

    The apostrophe is substituted rather than escaped. Measured against a
    `textfile=` reference render, drawtext silently *drops* an ASCII apostrophe
    however it is escaped -- \\', \\\\', quoted or not, all render "LAquila"
    for "L'Aquila" -- so the only forms that reach the screen are a temp file per
    caption or U+2019, which is the correct typographic mark regardless.
    """
    stripped = "".join(c for c in text if c == " " or (ord(c) >= 32 and ord(c) != 127))
    for old, new in (
        ("\\", "\\\\"),
        (":", "\\:"),
        # Measured: drawtext drops an ASCII apostrophe however it is escaped.
        ("'", "’"),
        ("%", "\\%"),
        ("[", "\\["),
        ("]", "\\]"),
        (";", "\\;"),
    ):
        stripped = stripped.replace(old, new)
    return stripped


def _overlay(
    label: str,
    text: str,
    style: CaptionStyle,
    x: int,
    y: int,
    window: str,
    fade: str = "",
    *,
    is_hdr: bool = False,
) -> str:
    """An `overlay` of the caption's image, as a piece of the decoder's filter chain.

    The chain is joined with commas, so this closes it into a labelled pad,
    opens the image as a second input, and hands the overlaid result on to
    whatever filter comes next.

    The image is converted to limited range before it meets the frame. Left
    to itself, FFmpeg 8.1 negotiates the overlay in full range (the PNG's)
    and stretches the whole untagged frame to match, which the rawvideo pipe
    then reads as limited: the video under the caption brightens.
    """
    path, dx, dy = render_caption(text, style)
    # WHY: overlay composites in 8-bit yuv420 unless told otherwise, the whole shot with it.
    depth = ":format=yuv420p10" if is_hdr else ""
    return (
        f"null[{label}_frame];movie={filter_path(path)},scale=out_range=tv,setparams=range=tv{fade}[{label}_text];"
        f"[{label}_frame][{label}_text]overlay=x={x + dx}:y={y + dy}{depth}{window}"
    )


def caption_filters(
    caption: ClipCaption,
    width: int,
    height: int,
    *,
    is_hdr: bool = False,
    font_path: str | None = None,
    frame_window: tuple[int, int] | None = None,
    drawtext: bool = True,
    fades: tuple[int, int] = (0, 0),
    fps: int = 30,
) -> list[str]:
    """FFmpeg drawtext filters: the place top-left, the date bottom-right (a stacked
    caption puts the place over the date).

    Small translucent uppercase, anchored at constant y in both orientations.
    A light outline preserves readability without making every clip a title.
    With `drawtext` False (this FFmpeg has none) every caption is an image; one
    with no font file to draw it is left out, since a filter FFmpeg does not have
    stops the clip's decoder and leaves a frozen frame where the picture was.
    """
    short_side = min(width, height)
    font_size = max(12, round(short_side * _FONT_RATIO))
    inset = round(short_side * _MARGIN_RATIO)
    line = round(font_size * 1.05)
    window = fade = image_fade = ""
    if frame_window is not None:
        start, end = frame_window
        window = f":enable='gte(n,{start})*lt(n,{end})'"
        fade = _fade(start, end, *fades)
        image_fade = _image_fade(start, end, *fades, fps)
    pen = _Pen(font_path, is_hdr, drawtext, window, fade, image_fade)
    place = display_upper(caption.place)
    place_size = font_size
    if font_path and place and Path(font_path).is_file():
        place, place_size = _fitted_place(place, font_path, font_size, width - 2 * inset)
    day = display_upper(caption.date)
    # Stacked, the place sits over the date, right-aligned with it, or on the date's
    # own line when there is none. Its letters stand as far above the date as a caption
    # stands from the frame's edge: a line apart, an accent on the date touched them.
    rise = inset + line + (round(place_size * _CAPITAL_RATIO) + inset if day else 0)

    def place_image_at(style: CaptionStyle) -> tuple[int, int]:
        if caption.stacked:
            return width - text_width(place, style) - inset, height - rise
        return inset, inset

    place_at = (f"w-tw-{inset}", f"h-{rise}") if caption.stacked else (str(inset), str(inset))
    drawn = [
        pen.draw("place", place, place_size, place_at, place_image_at),
        pen.draw(
            "date",
            day,
            font_size,
            (f"w-tw-{inset}", f"h-{inset}-{line}"),
            lambda style: (width - text_width(day, style) - inset, height - inset - line),
        ),
    ]
    filters = [one for one in drawn if one]
    if not drawtext and (place or day) and not filters:
        logger.warning("This FFmpeg has no drawtext and no caption font was found: no caption")
    return filters


def _fade(start: int, end: int, rising: int, falling: int) -> str:
    """drawtext's opacity for a caption that comes up over its first frames and goes over its last."""
    shares = []
    if rising > 1:
        shares.append(f"clip((n-{start})/{rising},0,1)")
    if falling > 1:
        shares.append(f"clip(({end - 1}-n)/{falling - 1},0,1)")
    if not shares:
        return ""
    return f":alpha='{shares[0] if len(shares) == 1 else f'min({shares[0]},{shares[1]})'}'"


def _image_fade(start: int, end: int, rising: int, falling: int, fps: int) -> str:
    """The same for a caption drawn as an image: one picture, so it is repeated on the film's own
    frames for as long as it shows, and its opacity follows them."""
    steps = []
    if rising > 1:
        steps.append(f"fade=t=in:s={start}:n={rising}:alpha=1")
    if falling > 1:
        steps.append(f"fade=t=out:s={max(start, end - falling)}:n={falling}:alpha=1")
    if not steps:
        return ""
    return "," + ",".join([f"loop=loop={end}:size=1,settb=1/{fps},setpts=N", *steps])


@dataclass(frozen=True)
class _Pen:
    """How this clip's captions are drawn: drawtext where it can, an image where it cannot."""

    font_path: str | None
    is_hdr: bool
    drawtext: bool
    window: str
    fade: str = ""
    image_fade: str = ""

    def draw(
        self,
        label: str,
        text: str,
        size: int,
        drawn_at: tuple[str, str],
        image_at: Callable[[CaptionStyle], tuple[int, int]],
    ) -> str | None:
        """One caption's filter, or None when there is nothing to draw or nothing to draw it."""
        if self.font_path and self._as_image(text):
            style = _style(self.font_path, size, self.is_hdr)
            x, y = image_at(style)
            return _overlay(
                label, text, style, x, y, self.window, self.image_fade, is_hdr=self.is_hdr
            )
        if not text or not self.drawtext:
            return None
        options = _drawtext_options(size, self.is_hdr, self.font_path) + self.window + self.fade
        return f"drawtext=text='{_escape(text)}'{options}:x={drawn_at[0]}:y={drawn_at[1]}"

    def _as_image(self, text: str) -> bool:
        """An image when drawtext cannot draw the text, or there is no drawtext at all."""
        assert self.font_path is not None  # noqa: S101
        if not text or not Path(self.font_path).is_file():
            return False
        return not self.drawtext or needs_image(text, self.font_path)


def _style(font_path: str, font_size: int, is_hdr: bool) -> CaptionStyle:
    return CaptionStyle(
        font_path,
        font_size,
        _HDR_RGB if is_hdr else _SDR_RGB,
        max(1, font_size // 24),
        max(1, font_size // 32),
    )


def _drawtext_options(font_size: int, is_hdr: bool, font_path: str | None) -> str:
    """drawtext's look at this size: the same colour, outline and shadow `_style` draws."""
    options = (
        f":fontsize={font_size}"
        f":fontcolor={_HDR_COLOUR if is_hdr else _SDR_COLOUR}@0.85"
        f":borderw={max(1, font_size // 24)}:bordercolor=black@0.45"
        ":shadowcolor=black@0.35"
        f":shadowx={max(1, font_size // 32)}:shadowy={max(1, font_size // 32)}"
    )
    return f":fontfile={filter_path(font_path)}{options}" if font_path else options


def _fitted_place(place: str, font_path: str, font_size: int, max_width: int) -> tuple[str, int]:
    """The place caption and the size it fits the frame at: smaller first, shorter last (#2637).

    The same rule as the map pins' labels (`fit_pin_label_font`): a long name shrinks
    so it never runs off a portrait frame, down to a size that still reads beside the
    date; only a name too long even there loses its end to an ellipsis.
    """
    min_size = max(12, round(font_size * _MIN_PLACE_SCALE))
    size = shrink_to_width(
        lambda at: text_width(place, _style(font_path, at, is_hdr=False)),
        font_size,
        max_width,
        min_size,
    )
    fitted = _style(font_path, size, is_hdr=False)
    if text_width(place, fitted) <= max_width:
        return place, size
    shortened = place
    while shortened and text_width(f"{shortened}…", fitted) > max_width:
        shortened = shortened[:-1].rstrip(" ,")
    return f"{shortened}…", size


def caption_font_path() -> str | None:
    """The captions' font file: Outfit SemiBold, the flagship title family.

    One face for every caption rather than chasing the run's title style —
    consistent product typography, and the bundled file needs no network.
    None falls back to drawtext's default rather than failing the render.
    """
    from immich_memories.titles.fonts import get_font_path

    path = get_font_path("Outfit", "SemiBold")
    return str(path) if path else None


def caption_frame_windows(
    clips: list,
    transitions: list[str],
    fps: int,
    fade_frames: int,
    under_joins: Sequence[tuple[int, int]] | None = None,
) -> list[tuple[int, int] | None]:
    """Keep burnt-in captions out of both sides of each dissolve and dip.

    A clip too short to hold a body between its fades gets no window at all.
    The alternative is a window FFmpeg can never satisfy, which drops that
    clip's caption silently. `under_joins` has the frames a drawn join takes from each clip's
    own start and end.
    """
    windows: list[tuple[int, int] | None] = []
    joined = under_joins or [(0, 0)] * len(clips)
    for clip, incoming, outgoing, (opening, closing) in zip(
        clips, ["cut", *transitions], [*transitions, "cut"], joined, strict=True
    ):
        start = max(opening, edge_frames(incoming, fade_frames))
        end = int(clip.duration * fps) - max(closing, edge_frames(outgoing, fade_frames))
        timing = getattr(clip, "slot_timing", None)
        if timing is not None:
            landed = timing.landed
            # A shared slot's caption shows only while its cells are in place. They were
            # timed to the joins predicted when the slot was made; a card put in front of
            # it later can only make the film's own join shorter.
            start = max(start, math.ceil(landed[0] * fps))
            end = min(end, int(landed[1] * fps))
        shows = getattr(clip, "caption_shows", None)
        if shows is not None:
            start = max(start, math.ceil(shows[0] * fps))
            end = min(end, math.floor(min(shows[1], clip.duration) * fps))
            # An empty window stays one: no caption is better than one beside other pictures.
            windows.append((start, max(start, end)))
            continue
        windows.append((start, end) if start < end else None)
    return windows


def timeline_captions(
    clips: list,
    date_overlay: bool,
    place_overlay: bool,
    locale_code: str = "en",
) -> tuple[list[ClipCaption] | None, str | None]:
    """Captions for the whole sequence, or nothing when neither flag is set.

    Timeline-aware (independent dedupe, span-relative dates), so computed once for
    the sequence rather than per decoder.
    """
    if not (date_overlay or place_overlay):
        return None, None
    captions = captions_for_timeline(clips, place=place_overlay, locale_code=locale_code)
    if not date_overlay:
        captions = [ClipCaption(place=c.place) for c in captions]
    return captions, caption_font_path()
