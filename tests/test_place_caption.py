"""Place names in the per-clip caption (#313, reworked in #464/#465).

`AssemblyClip.location_name` is already populated from Immich EXIF as
"City, Country". Escaping is mandatory: a colon separates drawtext's own
options, so an unescaped place name does not merely look wrong, it fails the
filter graph. Timeline semantics (dedupe, date wording) live in
test_caption_timeline.py.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.caption_image import drawtext_available
from immich_memories.processing.clip_caption import (
    ClipCaption,
    caption_filters,
    caption_font_path,
    caption_frame_windows,
    captions_for_timeline,
)
from immich_memories.processing.slot_timing import SlotTiming


def _clip(date: str | None = "2026-01-05", place: str | None = None) -> AssemblyClip:
    return AssemblyClip(
        path=Path("/x.mp4"), duration=4.0, date=date, asset_id="x", location_name=place
    )


def _place_filter(text: str) -> str:
    (only,) = caption_filters(ClipCaption(place=text), 1920, 1080)
    return only


class TestPlaceInTheCaption:
    def test_place_is_shown_when_asked_for(self):
        (caption,) = captions_for_timeline([_clip(place="Paris, France")], place=True)

        assert caption.place == "Paris, France"

    def test_place_is_left_out_unless_asked_for(self):
        (caption,) = captions_for_timeline([_clip(place="Paris, France")])

        assert caption.place == ""

    def test_a_clip_without_a_place_still_captions_its_date(self):
        (caption,) = captions_for_timeline([_clip(place=None)], place=True)

        assert caption.place == "" and caption.date != ""

    def test_a_clip_with_none_of_the_cut_s_shots_has_no_caption_and_takes_none_away(self):
        faces = _clip(date="2026-01-05", place="Paris, France")
        faces.extra = True

        first, second = captions_for_timeline(
            [faces, _clip(date="2026-01-05", place="Paris, France")], place=True
        )

        assert (first.date, first.place) == ("", "")
        assert second.place == "Paris, France" and second.date != ""

    def test_place_alone_when_the_clip_has_no_date(self):
        (caption,) = captions_for_timeline([_clip(date=None, place="Paris, France")], place=True)

        assert caption.place == "Paris, France" and caption.date == ""

    def test_a_shared_slot_has_one_caption_block_in_the_date_s_corner(self):
        slot = AssemblyClip(
            path=Path("/x.mp4"),
            duration=4.0,
            date="2026-01-05",
            asset_id="x",
            location_name="Paris, France",
            cells=(_clip(), _clip()),
        )
        (caption,) = captions_for_timeline([slot], place=True)

        place, day = caption_filters(caption, 1920, 1080, drawtext=True)

        assert caption.stacked
        # Right-aligned with the date, its letters as far above it as the date is from the edge.
        assert place.endswith(":x=w-tw-59:y=h-203")
        assert day.endswith(":x=w-tw-59:y=h-59-50")

    @pytest.mark.parametrize("canvas", [(1920, 1080), (1080, 1920)])
    @pytest.mark.parametrize("drawtext", [True, False])
    def test_a_shared_slot_s_place_and_date_never_touch(self, canvas, drawtext):
        """Drawn over a grey frame, the two lines have a clear margin between their letters."""
        if drawtext and not drawtext_available():
            pytest.skip("this FFmpeg has no drawtext")
        width, height = canvas
        caption = ClipCaption("Orléans", "23 décembre 2023", stacked=True)
        filters = caption_filters(
            caption, width, height, font_path=caption_font_path(), drawtext=drawtext
        )
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=gray:s={width}x{height}:r=1:d=1",
             "-vf", ",".join(filters), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
            capture_output=True, check=True,
        ).stdout  # fmt: skip
        letters = np.frombuffer(raw, np.uint8).reshape(height, width).max(axis=1) > 180
        rows = np.flatnonzero(letters)
        breaks = np.flatnonzero(np.diff(rows) > 1)
        gap = int(np.diff(rows)[breaks].max())

        # The margin, less the accents both lines carry here: more than a capital's height.
        assert gap >= 0.04 * min(canvas)

    def test_a_shared_slot_s_caption_shows_only_while_its_cells_are_in_place(self):
        single = _clip()
        slot = AssemblyClip(
            path=Path("/x.mp4"),
            duration=5.3,
            asset_id="s",
            cells=(_clip(), _clip()),
            slot_timing=SlotTiming(5.3, 0.3, 0.3, "slide"),
        )

        windows = caption_frame_windows([single, slot, single], ["fade", "fade"], 30, 15)

        assert windows[1] == (27, 132)

    def test_a_shorter_join_than_the_cells_were_timed_to_still_waits_for_them(self):
        """A card put in front of a slot after it was made turns the long fade its cells
        come in over into a fade: the caption still waits for the cells."""
        slot = AssemblyClip(
            path=Path("/x.mp4"),
            duration=5.4,
            asset_id="s",
            cells=(_clip(), _clip()),
            slot_timing=SlotTiming(5.4, 0.4, 0.3, "slide"),
        )

        windows = caption_frame_windows([_clip(), slot, _clip()], ["fade", "fade"], 30, 15)

        assert windows[1] == (30, 135)

    def test_a_single_shot_keeps_the_place_top_left(self):
        (caption,) = captions_for_timeline([_clip(place="Paris, France")], place=True)

        place, _ = caption_filters(caption, 1920, 1080, drawtext=True)

        assert not caption.stacked and ":x=59:y=59" in place


class TestEscaping:
    """drawtext parses its own options out of the value; a raw colon breaks it."""

    def test_a_colon_is_escaped(self):
        assert "\\:" in _place_filter("Tel Aviv: Yafo")

    def test_an_apostrophe_survives_as_a_typographic_one(self):
        """Measured: drawtext drops an ASCII apostrophe however it is escaped,
        rendering "LAquila". U+2019 is the only form that reaches the screen."""
        out = _place_filter("L'Aquila")

        assert "L\u2019AQUILA" in out
        assert "L'AQUILA" not in out

    def test_a_backslash_is_escaped_before_anything_else(self):
        """Escaping backslash last would double-escape what came before it."""
        assert "\\\\" in _place_filter("a\\b")


class TestPlaceFitsTheFrame:
    """A long place shrinks, then shortens, so it never runs off the frame (#2637)."""

    # Long enough to overflow a portrait frame at the caption size, short enough for landscape.
    LONG = "Arrondissement de Ménara, Marruecos"
    # Too long even once shrunk: only an ellipsis keeps it inside a portrait frame.
    VERY_LONG = "Ouahat Sidi Brahim, Arrondissement de Ménara, Marrakech-Safi, Marruecos"

    @staticmethod
    def _drawn(text: str, width: int, height: int) -> tuple[str, int]:
        import re

        from immich_memories.processing.clip_caption import caption_font_path

        (only,) = caption_filters(
            ClipCaption(place=text), width, height, font_path=caption_font_path()
        )
        size = int(re.search(r":fontsize=(\d+)", only).group(1))
        shown = re.search(r"text='(.*?)'", only).group(1)
        return shown, size

    @staticmethod
    def _width(text: str, size: int) -> int:
        from immich_memories.processing.caption_image import CaptionStyle, text_width
        from immich_memories.processing.clip_caption import caption_font_path

        return text_width(text, CaptionStyle(caption_font_path(), size, (255, 255, 255), 2, 1))

    def test_a_long_place_shrinks_inside_a_portrait_frame(self):
        shown, size = self._drawn(self.LONG, 1080, 1920)
        inset = round(1080 * 0.055)

        assert shown == self.LONG.upper()  # shrunk, not shortened
        assert size < round(1080 * 0.0444)
        assert self._width(shown, size) <= 1080 - 2 * inset

    def test_the_same_place_keeps_its_size_in_landscape(self):
        shown, size = self._drawn(self.LONG, 1920, 1080)

        assert shown == self.LONG.upper()
        assert size == round(1080 * 0.0444)

    def test_a_place_too_long_to_shrink_is_shortened_last(self):
        shown, size = self._drawn(self.VERY_LONG, 1080, 1920)
        inset = round(1080 * 0.055)

        assert shown.endswith("…")
        assert size == round(round(1080 * 0.0444) * 0.6)
        assert self._width(shown, size) <= 1080 - 2 * inset
