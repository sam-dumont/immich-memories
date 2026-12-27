"""The words over a film's pictures are drawn heavy, in every style, to be read at phone size."""

from __future__ import annotations

import numpy as np
import pytest

from immich_memories.titles.cpu_video import standing_words
from immich_memories.titles.generator import TitleScreenConfig, TitleScreenGenerator
from immich_memories.titles.renderer_pil import RenderSettings, TitleRenderer
from immich_memories.titles.styles import PRESET_STYLES


@pytest.mark.parametrize("name", sorted(PRESET_STYLES))
def test_a_title_and_its_cards_have_one_heavy_weight(name: str, tmp_path) -> None:
    generator = TitleScreenGenerator(TitleScreenConfig(), PRESET_STYLES[name], output_dir=tmp_path)
    styles = [
        generator.style,
        generator.month_words(3, 2024).style,
        generator.year_words(2024).style,
        generator.location_words("Lisbon").style,
    ]
    fonts = [TitleRenderer(style, heaviest=True)._get_font(100) for style in styles]
    assert {font.getname() for font in fonts} == {("Montserrat", "Bold")}


def test_the_words_over_a_picture_carry_far_more_ink_than_a_card_with_a_colour(tmp_path) -> None:
    generator = TitleScreenGenerator(
        TitleScreenConfig(), PRESET_STYLES["soft_romantic"], output_dir=tmp_path
    )
    words, size = generator.month_words(3, 2024), (1080, 1920)
    plain = TitleRenderer(words.style, RenderSettings(*size)).render_frame(
        words.title, None, frame_number=600, transparent_background=True
    )
    standing = standing_words(words.title, None, words.style, size, hdr=False)
    heavy = standing._plate

    def ink(plate: np.ndarray) -> int:
        """The lettering alone: a shadow is dark."""
        return int(((plate[..., 3] > 128) & (plate[..., :3].min(-1) > 200)).sum())

    assert ink(heavy) > 1.3 * ink(np.asarray(plain)) > 0
