"""The words over a film's pictures are drawn heavy, in every style, to be read at phone size."""

from __future__ import annotations

from dataclasses import replace
from functools import partial

import numpy as np
import pytest

from immich_memories.processing.encoding_plan import HdrTransfer, OutputCodec
from immich_memories.processing.film_light import as_film, nits_of
from immich_memories.titles import generator as generator_module
from immich_memories.titles.cpu_video import standing_words
from immich_memories.titles.encoding import standalone_title_encoding_plan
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
    standing = standing_words(words.title, None, words.style, size, transfer=HdrTransfer.NONE)
    heavy = standing._plate

    def ink(plate: np.ndarray) -> int:
        """The lettering alone: a shadow is dark."""
        return int(((plate[..., 3] > 128) & (plate[..., :3].min(-1) > 200)).sum())

    assert ink(heavy) > 1.3 * ink(np.asarray(plain)) > 0


@pytest.mark.parametrize(("transfer", "drawn"), [("none", 255), ("pq", 158), ("hlg", 207)])
def test_the_letters_of_a_card_are_as_light_in_every_hdr_film(transfer, drawn, tmp_path):
    """300 nits is another value in PQ than in HLG; a standard film has its own white."""
    generator = TitleScreenGenerator(
        TitleScreenConfig(), PRESET_STYLES["soft_romantic"], output_dir=tmp_path
    )
    words = generator.month_words(3, 2024)
    style = replace(words.style, text_color="#FFFFFF")

    plate = standing_words(words.title, None, style, (360, 640), transfer=HdrTransfer(transfer))

    assert int(plate._plate[..., :3].max()) == pytest.approx(drawn, abs=1)


def _letters(tmp_path, monkeypatch, transfer: str, behind: list[float], *, beside: float = 5.0):
    """The letters of a card in an HDR film whose picture has this light behind the words, moment
    by moment, and `beside` everywhere else."""
    plan = replace(
        standalone_title_encoding_plan(),
        codec=OutputCodec.H265,
        target_transfer=HdrTransfer(transfer),
        pixel_format="yuv420p10le",
    )
    config = TitleScreenConfig(resolution="720p", orientation="portrait", encoding_plan=plan)
    generator = TitleScreenGenerator(config, output_dir=tmp_path)

    def pictures():
        for nits in behind:
            light = np.full((160, 90, 3), beside)
            light[60:100] = nits
            yield as_film((light / 203) ** (1 / 2.4), transfer).astype(np.float32)

    drawn = {}
    # WHY: the letters are looked at before the encoder gets them
    monkeypatch.setattr(
        generator_module, "create_cpu_title_video", lambda **asked: drawn.update(asked)
    )
    card = generator.generate_picture_card(generator.month_words(3, 2024), pictures)
    letters = card.words._plate[..., 1].max() / np.float64(255)
    seen = float(nits_of(np.array([letters]), transfer)[0])
    # The card's file and the joins beside it have the same letters.
    assert drawn["nits"] == pytest.approx(seen, rel=0.03)
    return seen


@pytest.mark.parametrize("transfer", ["pq", "hlg"])
def test_letters_get_lighter_only_with_what_lies_behind_them(transfer, tmp_path, monkeypatch):
    letters = partial(_letters, tmp_path, monkeypatch, transfer)
    ordinary = letters([110.0])

    assert ordinary == pytest.approx(300, rel=0.03)
    assert letters([20.0], beside=800.0) == ordinary
    assert letters([240.0]) == pytest.approx(600, rel=0.03)
    assert letters([20.0, 240.0, 20.0]) == pytest.approx(600, rel=0.03)
    assert letters([900.0]) == pytest.approx(1000, rel=0.03)
