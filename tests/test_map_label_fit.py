"""A long place name shrinks to fit a portrait map card (#1954 cases 13, 14).

Owner ruling: a word wider than the safe width — "Saint-Jean-Cap-Ferrat", a
long Greek compound, a long Korean phrase — does not break on its own, so it
must shrink instead. Short names must render exactly as before.
"""

from __future__ import annotations

from PIL import Image, ImageDraw

from immich_memories.titles.map_animation import _map_font as _FONT
from immich_memories.titles.map_renderer import fit_title_lines

_FR = "Saint-Jean-Cap-Ferrat"
_GREEK = "Αγία Παρασκευή Λακωνίας"
_CYRILLIC = "Петропавловск-Камчатский"
_CJK = "乌鲁木齐天山天池国家地质公园"
_KOREAN = "제주특별자치도 서귀포시 성산일출봉"


def _draw() -> ImageDraw.ImageDraw:
    return ImageDraw.Draw(Image.new("RGBA", (10, 10)))


class TestFitTitleLines:
    def test_a_short_name_is_unchanged(self):
        draw = _draw()
        base_font = _FONT(120)

        lines, font = fit_title_lines(_FR, draw, base_size=120, font_of=_FONT, max_width=10_000)

        assert lines == [_FR]
        assert getattr(font, "size", None) == getattr(base_font, "size", None)

    def test_a_long_hyphenated_name_shrinks_to_fit_a_portrait_card(self):
        draw = _draw()
        max_width = 1080 * 0.88  # portrait card safe width (6% margin each side)

        lines, font = fit_title_lines(_FR, draw, base_size=130, font_of=_FONT, max_width=max_width)

        widths = [draw.textbbox((0, 0), line, font=font)[2] for line in lines]
        assert max(widths) <= max_width
        assert font.size < 130  # it actually shrank, not just wrapped

    def test_never_shrinks_below_the_floor(self):
        draw = _draw()

        _, font = fit_title_lines(
            _CJK, draw, base_size=130, font_of=_FONT, max_width=50, min_size=18
        )

        assert font.size >= 18

    def test_at_most_two_lines(self):
        draw = _draw()

        lines, _ = fit_title_lines(
            "one two three four five six seven", draw, base_size=60, font_of=_FONT, max_width=10
        )

        assert len(lines) <= 2

    def test_a_long_multi_word_french_name_keeps_every_word(self):
        """Regression: the fit check used to slice to `max_lines` before measuring
        width, so a name that wrapped to 3+ lines at the base size silently lost
        every word past the second line instead of shrinking further.
        """
        draw = _draw()
        text = "La Chapelle-Saint-Mesmin Loiret Centre-Val de Loire"
        max_width = 1080 * 0.88

        lines, font = fit_title_lines(text, draw, base_size=130, font_of=_FONT, max_width=max_width)

        rendered_words = " ".join(lines).replace("…", "").split()
        assert set(rendered_words) == set(text.split())
        widths = [draw.textbbox((0, 0), line, font=font)[2] for line in lines]
        assert max(widths) <= max_width

    def test_a_trailing_comma_from_word_wrap_is_stripped(self):
        """A region name wrapped away from its city leaves a dangling comma
        on the city's line — it reads as unfinished, so it is dropped.
        """
        draw = _draw()
        text = "Petite ville de Bourg-en-Bresse, Auvergne-Rhône-Alpes"
        max_width = 1080 * 0.88

        lines, _ = fit_title_lines(text, draw, base_size=130, font_of=_FONT, max_width=max_width)

        assert not any(line.endswith(",") for line in lines)
        rendered_words = " ".join(lines).replace(",", "").split()
        assert set(rendered_words) == set(text.replace(",", "").split())

    def test_a_long_hyphenated_word_breaks_at_a_hyphen_before_shrinking_far(self):
        """Below 75% of the base size, a line still too wide breaks at a hyphen
        instead of shrinking all the way down to fit as one unbroken word —
        it reads better larger than tiny-but-whole.
        """
        draw = _draw()
        max_width = 1080 * 0.88

        lines, font = fit_title_lines(_FR, draw, base_size=130, font_of=_FONT, max_width=max_width)

        assert any(line.endswith("-") for line in lines)
        # Breaking at a hyphen keeps the font well above the 18px floor.
        assert font.size > 18

    def test_a_pathological_name_truncates_with_an_ellipsis_not_silently(self):
        """At the font floor, a name that still does not fit in `max_lines` is
        marked as cut — never just dropped without a trace.
        """
        draw = _draw()
        text = "one two three four five six seven eight nine ten eleven twelve"

        lines, _ = fit_title_lines(
            text, draw, base_size=20, font_of=_FONT, max_width=40, min_size=18
        )

        assert len(lines) <= 2
        assert lines[-1].endswith("…")


class TestFitTitleLinesOtherScripts:
    def test_greek_fits_a_portrait_card(self):
        draw = _draw()
        max_width = 1080 * 0.88

        lines, font = fit_title_lines(
            _GREEK, draw, base_size=130, font_of=_FONT, max_width=max_width
        )

        widths = [draw.textbbox((0, 0), line, font=font)[2] for line in lines]
        assert max(widths) <= max_width

    def test_cyrillic_fits_a_portrait_card(self):
        draw = _draw()
        max_width = 1080 * 0.88

        lines, font = fit_title_lines(
            _CYRILLIC, draw, base_size=130, font_of=_FONT, max_width=max_width
        )

        widths = [draw.textbbox((0, 0), line, font=font)[2] for line in lines]
        assert max(widths) <= max_width

    def test_korean_fits_a_portrait_card(self):
        draw = _draw()
        max_width = 1080 * 0.88

        lines, font = fit_title_lines(
            _KOREAN, draw, base_size=130, font_of=_FONT, max_width=max_width
        )

        widths = [draw.textbbox((0, 0), line, font=font)[2] for line in lines]
        assert max(widths) <= max_width
