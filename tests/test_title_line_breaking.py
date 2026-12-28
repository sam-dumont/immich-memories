"""Where a title breaks into lines: inside the frame, at a sensible place, in few lines."""

from __future__ import annotations

import pytest
from PIL import ImageFont

from immich_memories.titles.line_breaking import wrap_lines


def _font(size: int = 40) -> ImageFont.FreeTypeFont:
    # WHY Pillow's bundled face: line widths must not depend on the machine's fonts.
    return ImageFont.load_default(size=size)


def _width(text: str, font) -> float:
    left, _, right, _ = font.getbbox(text)
    return right - left


def test_a_title_with_no_spaces_breaks_between_its_characters_to_stay_inside():
    font = _font()
    title = "我们一家人在云南大理和丽江的夏天旅行回忆"
    limit = _width(title, font) / 2.5

    lines = wrap_lines(title, font, limit)

    assert "".join(lines) == title
    assert all(_width(line, font) <= limit for line in lines)


def test_a_separator_never_opens_a_line_and_a_year_stays_with_its_season():
    font = _font()
    title = "CANARY ISLANDS · TWO WEEKS SUMMER 2025"
    for limit in range(120, int(_width(title, font)), 20):
        lines = wrap_lines(title, font, limit)
        assert not any(line.split()[0] in {"·", "2025"} for line in lines), (limit, lines)


def test_the_lines_are_balanced_rather_than_leaving_one_word_behind():
    font = _font()
    title = "ZWEI WOCHEN IN DEN NIEDERLANDEN SOMMER"
    limit = _width("ZWEI WOCHEN IN DEN NIEDERLANDEN", font) + 5

    lines = wrap_lines(title, font, limit)

    assert len(lines) == 2
    assert min(len(line.split()) for line in lines) >= 2


def test_a_cjk_word_that_fits_on_a_line_is_not_cut():
    font = _font()
    title = "プーリア州, イタリア · 2週間, 2025年の夏"
    limit = _width("プーリア州, イタリア · 2週間,", font) + 5

    lines = wrap_lines(title, font, limit)

    assert all("イタリア" in line or "イ" not in line for line in lines)
    assert all("2週間" in line or "週" not in line for line in lines)


# A title of each shape the app writes, in several of its languages.
_TITLES = (
    "23 décembre · 2008–2025",
    "23. Dezember · 2008–2025",
    "December 23 · 2008–2025",
    "23. prosince · 2008–2025",
    "Anniversaire de Kit · 2003–2026",
    "Anniversaire de Maximilienne-Alexandrine · 2003–2026",
    "Kit, Pat & Lou · 2025",
    "CANARY ISLANDS · TWO WEEKS SUMMER 2025",
    "生日快乐 · 2008–2025",
    "Réveillon du Nouvel An · 2021",
)


@pytest.mark.parametrize("title", _TITLES)
def test_no_line_starts_ends_or_consists_of_a_separator(title):
    font = _font()
    for limit in range(60, int(_width(title, font)) + 20, 15):
        lines = wrap_lines(title, font, limit)
        assert not any(line.startswith("·") or line.endswith("·") for line in lines), (limit, lines)
        assert "".join(" ".join(lines).split()).replace("·", "") == "".join(title.split()).replace(
            "·", ""
        ), "only a separator may be dropped"


def test_a_day_across_the_years_breaks_at_its_separator_and_drops_it():
    font = _font()
    limit = _width("23 décembre ·", font) + 1

    assert wrap_lines("23 décembre · 2008–2025", font, limit) == ["23 décembre", "2008–2025"]


def test_a_part_that_needs_two_lines_does_not_share_one_with_the_next():
    font = _font()
    title = "Anniversaire de Maximilienne · 2003–2026"
    limit = _width("Maximilienne · 2003–2026", font) + 1

    assert wrap_lines(title, font, limit) == ["Anniversaire de", "Maximilienne", "2003–2026"]


@pytest.mark.parametrize(
    ("title", "widest", "lines"),
    [
        ("Anniversaire de Kit", "Anniversaire de", ["Anniversaire", "de Kit"]),
        ("24 juin 2021", "24 juin", ["24 juin", "2021"]),
        ("24. června 2021", "24. června", ["24. června", "2021"]),
        ("June 24, 2021", "June 24,", ["June 24", "2021"]),
        ("5 de junho de 2021", "5 de junho", ["5 de junho", "de 2021"]),
        ("Kit, Charlotte et Dominique", "Charlotte et Dominique", None),
    ],
)
def test_a_short_word_is_not_left_alone_on_a_line(title, widest, lines):
    font = _font()

    wrapped = wrap_lines(title, font, _width(widest, font) + 1)

    assert lines is None or wrapped == lines
    assert not any(len(line.strip(",.")) <= 3 for line in wrapped), wrapped


def test_a_short_name_that_is_a_whole_part_keeps_its_line():
    font = _font()

    assert wrap_lines("Kit · 2003–2026", font, _width("2003–2026", font) + 1) == [
        "Kit",
        "2003–2026",
    ]


def test_an_arrow_means_to_and_stays_on_its_line():
    font = _font()

    assert wrap_lines("Copenhagen → Nordkapp", font, _width("Copenhagen →", font) + 1) == [
        "Copenhagen →",
        "Nordkapp",
    ]


def test_a_trips_map_title_breaks_between_its_parts():
    from PIL import Image, ImageDraw

    from immich_memories.titles.map_animation import _map_font
    from immich_memories.titles.map_renderer import fit_title_lines

    draw = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    lines, _font_used = fit_title_lines(
        "CRÈTE, GRÈCE · DEUX SEMAINES, ÉTÉ 2025",
        draw,
        base_size=97,
        font_of=_map_font,
        max_width=1689,
    )

    assert lines == ["CRÈTE, GRÈCE", "DEUX SEMAINES, ÉTÉ 2025"]


def test_a_part_shares_a_line_rather_than_cost_the_title_a_line_and_its_size():
    font = _font()
    title = "Bartholomew, Kit, Wilhelmina & Lou · 2025"

    lines = wrap_lines(title, font, _width("Kit, Wilhelmina", font) + 1)

    assert lines == ["Bartholomew,", "Kit, Wilhelmina", "& Lou · 2025"]


def test_a_name_breaks_at_its_hyphen_only_when_asked_and_only_when_it_must():
    font = _font()
    title = "Maximilienne-Alexandrine's birthday · 2026"
    narrow = _width("birthday · 2026", font) + 1
    whole = _width("Maximilienne-Alexandrine's", font) + 1

    assert wrap_lines(title, font, narrow)[0] == "Maximilienne-Alexandrine's"
    assert wrap_lines(title, font, narrow, split_names=True) == [
        "Maximilienne-",
        "Alexandrine's",
        "birthday · 2026",
    ]
    assert wrap_lines(title, font, whole, split_names=True)[0] == "Maximilienne-Alexandrine's"
    assert wrap_lines("Kit 2013-2026", font, 60, split_names=True)[-1].endswith("2013-2026")


@pytest.mark.parametrize(
    ("title", "at_least"),
    [
        # What it was drawn at when its last name shared a line with a hanging separator.
        ("Bartholomew, Kit, Wilhelmina & Lou · 2025", 87),
        # 40 px with the name in one piece.
        ("Anniversaire de Maximilienne-Alexandrine · 2026", 65),
        ("Maximilienne-Alexandrine's birthday · 2026", 65),
    ],
)
def test_a_portrait_title_keeps_its_text_as_large_as_an_allowed_break_lets_it(title, at_least):
    from types import SimpleNamespace

    from immich_memories.titles.kernel_text import TitleTextRenderer

    config = SimpleNamespace(
        width=1080,
        height=1920,
        hdr=False,
        text_color="#FFFFFF",
        rim_color=None,
        use_sdf_text=False,
        enable_shadow=False,
        shadow_opacity=0.0,
        font_family="Montserrat",
        title_size_ratio=0.14,
        subtitle_size_ratio=0.105,
        title_subtitle_gap_ratio=0.25,
    )

    plan = TitleTextRenderer(config, SimpleNamespace(frame=None)).plan_text_layers(title, None)

    assert plan.stack.title_size >= at_least
    assert plan.stack.title_lines <= 3
