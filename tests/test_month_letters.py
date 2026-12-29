"""The month cards of one film have letters of one size, whatever the month is called."""

from __future__ import annotations

import pytest

from immich_memories.titles.font_chain import title_font
from immich_memories.titles.fonts import get_font_path
from immich_memories.titles.generator import TitleScreenConfig, TitleScreenGenerator
from immich_memories.titles.month_letters import month_letters
from immich_memories.titles.renderer_pil import RenderSettings, TitleRenderer
from immich_memories.titles.safe_zones import safe_text_width
from immich_memories.titles.text_builder import generate_month_divider_text

UPRIGHT = (1080, 1920)


def _card(monkeypatch, tmp_path, size: str, month: int, locale: str):
    """The style and the words of one card, as the renderer is asked to draw them."""
    drawn = {}
    generator = TitleScreenGenerator(
        TitleScreenConfig(
            orientation=size, resolution="1080p", locale=locale, use_gpu_rendering=False
        ),
        output_dir=tmp_path,
    )
    # WHY: drawing the card is FFmpeg work; what is asked of the renderer is under test.
    monkeypatch.setattr(
        generator._rendering, "create_title_video", lambda **asked: drawn.update(asked)
    )
    generator.generate_month_divider(month, 2024)
    return drawn


@pytest.mark.parametrize("locale", ["en", "de", "fr", "ja"])
def test_every_month_of_an_upright_film_is_drawn_at_the_same_size(monkeypatch, tmp_path, locale):
    cards = [_card(monkeypatch, tmp_path, "portrait", month, locale) for month in range(1, 13)]

    assert len({card["style"].title_size_ratio for card in cards}) == 1
    for card in cards:
        style = card["style"]
        renderer = TitleRenderer(style, RenderSettings(*UPRIGHT))
        font = renderer._get_font(int(UPRIGHT[1] * style.title_size_ratio))
        assert renderer._get_text_metrics(card["title"], font).width <= safe_text_width(*UPRIGHT)


def test_a_wide_film_keeps_the_size_it_had(monkeypatch, tmp_path):
    card = _card(monkeypatch, tmp_path, "landscape", 9, "en")

    assert card["style"].title_size_ratio == 0.10
    assert card["style"].subtitle_size_ratio == pytest.approx(0.75)


@pytest.mark.parametrize("on_gpu", [False, True])
def test_the_longest_month_fills_the_room_on_either_renderer(on_gpu):
    """The graphics chip counts a title's size from the shorter side, the other from the height."""
    share = month_letters(UPRIGHT, "Montserrat", 2024, "en", wanted=0.10, on_gpu=on_gpu)

    size = int((min(UPRIGHT) if on_gpu else UPRIGHT[1]) * share)
    font = title_font(
        get_font_path("Montserrat", "Bold" if on_gpu else "Medium"), size, bold=on_gpu
    )
    box = font.getbbox(generate_month_divider_text(9, year=2024, locale="en"))
    room = safe_text_width(*UPRIGHT)
    assert 0.95 * room < box[2] - box[0] <= room
