"""Cards are planned first and drawn once the shots beside them are known."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from immich_memories.i18n import SUPPORTED_LOCALES
from immich_memories.processing.assembly_config import AssemblyClip, TitleScreenSettings
from immich_memories.processing.encoding_plan import HdrTransfer
from immich_memories.processing.picture_cards import PictureCards
from immich_memories.processing.title_divider_planner import TitleDividerPlanner
from immich_memories.titles.cpu_video import standing_words
from immich_memories.titles.generator import (
    GeneratedScreen,
    TitleScreenConfig,
    TitleScreenGenerator,
)
from immich_memories.titles.renderer_pil import RenderSettings, TitleRenderer


class _Generator(TitleScreenGenerator):
    """Says what it would draw instead of drawing it."""

    breaks = False

    def generate_picture_card(self, words, pictures):
        if self.breaks:
            raise RuntimeError("no encoder")
        return GeneratedScreen(
            Path(f"{words.title} over {'+'.join(pictures)}"), 2.0, "card", "words"
        )

    def generate_month_divider(self, month, year=None, is_birthday_month=False):
        return GeneratedScreen(Path(f"plain {month}"), 2.0, "month_divider")


class _Backdrops:
    """Every shot's picture is its name and end; an unreadable one has none."""

    def __init__(self, *unreadable: str) -> None:
        self.unreadable = unreadable

    def behind(self, before, after, seconds):
        assert seconds == 2.0
        shots = (before, ">"), (after, "<")
        return [
            f"{clip.asset_id}{side}"
            for clip, side in shots
            if clip is not None and clip.asset_id not in self.unreadable
        ] or None


def _drawn(tmp_path, backdrops, months=(1, 3, 6), progress=None, breaks=False):
    generator = _Generator(TitleScreenConfig(locale="en"), output_dir=tmp_path)
    generator.breaks = breaks
    cards = PictureCards(generator, backdrops)
    clips = [
        AssemblyClip(Path(f"{m}.mp4"), 3.0, date=f"2024-{m:02d}-05", asset_id=f"shot{m}")
        for m in months
    ]
    planner = TitleDividerPlanner(cards, TitleScreenSettings(divider_mode="month"))
    planned = planner.select_divider_strategy(clips, None, False)
    return cards.drawn(planned, progress)


def _film(tmp_path, backdrops, **how):
    return [str(clip.path) for clip in _drawn(tmp_path, backdrops, **how)]


def _joins(clips):
    return [clip.drawn_join and (clip.drawn_join.effect, clip.drawn_join.into) for clip in clips]


def test_a_card_is_drawn_over_the_shot_before_it_and_the_shot_after_it(tmp_path):
    assert _film(tmp_path, _Backdrops()) == [
        "1.mp4",
        "March 2024 over shot1>+shot3<",
        "3.mp4",
        "June 2024 over shot3>+shot6<",
        "6.mp4",
    ]


def test_the_shots_go_into_a_card_and_come_out_of_it_through_its_blur(tmp_path):
    clips = _drawn(tmp_path, _Backdrops())
    cards = [clip.asset_id for clip in clips if clip.is_title_screen]
    assert _joins(clips) == [
        ("into_card", cards[0]),
        ("out_of_card", "shot3"),
        ("into_card", cards[1]),
        ("out_of_card", "shot6"),
        None,
    ]


def test_a_card_drawn_plainly_has_no_joins_of_its_own(tmp_path):
    assert _joins(_drawn(tmp_path, _Backdrops(), breaks=True)) == [None] * 5


def test_a_shot_that_cannot_be_read_leaves_the_card_to_the_other_one(tmp_path):
    assert _film(tmp_path, _Backdrops("shot1"))[1] == "March 2024 over shot3<"


@pytest.mark.parametrize("breaks", [False, True])
def test_a_card_that_cannot_be_drawn_over_pictures_is_drawn_plainly(tmp_path, caplog, breaks):
    unreadable = () if breaks else ("shot1", "shot3")
    assert _film(tmp_path, _Backdrops(*unreadable), breaks=breaks)[1] == "plain 3"
    assert "drawn plainly" in caplog.text


def test_every_card_says_when_it_is_drawn(tmp_path):
    said = []
    _film(tmp_path, _Backdrops(), progress=lambda share, message: said.append((share, message)))
    assert [share for share, _ in said] == [0.0, 0.5]
    assert len({message for _, message in said}) == 2


def _letters(tmp_path, monkeypatch, locale, months, size=(1080, 1920)):
    """How large the words of each card are drawn, by what they say."""
    drawn = {}

    def noted(title, subtitle, style, **how):
        settings = RenderSettings(how["width"], how["height"], animated_background=False)
        drawn[title] = TitleRenderer(style, settings, heaviest=True).fitted_size(title)
        return how["output_path"]

    monkeypatch.setattr("immich_memories.titles.generator.create_cpu_title_video", noted)
    config = TitleScreenConfig(locale=locale, resolution_width=size[0], resolution_height=size[1])
    cards = PictureCards(TitleScreenGenerator(config, output_dir=tmp_path), _Backdrops())
    clips = [
        AssemblyClip(Path(f"{m}.mp4"), 3.0, date=f"2024-{m:02d}-05", asset_id=f"shot{m}")
        for m in months
    ]
    planner = TitleDividerPlanner(cards, TitleScreenSettings(divider_mode="month"))
    cards.drawn(planner.select_divider_strategy(clips, None, False))
    return drawn


@pytest.mark.parametrize("locale", SUPPORTED_LOCALES)
def test_all_the_months_of_a_film_have_letters_of_one_size(tmp_path, monkeypatch, locale):
    every = _letters(tmp_path, monkeypatch, locale, range(1, 13))

    assert len(every) == 11
    assert len(set(every.values())) == 1


def test_the_longest_month_decides_how_large_they_are(tmp_path, monkeypatch):
    film = _letters(tmp_path, monkeypatch, "fr", (1, 6, 7, 12))
    alone = _letters(tmp_path, monkeypatch, "fr", (1, 12))

    assert film["Décembre 2024"] == alone["Décembre 2024"]
    assert film["Juin 2024"] == film["Décembre 2024"]


def test_a_film_with_short_months_keeps_them_large(tmp_path, monkeypatch):
    short = _letters(tmp_path, monkeypatch, "fr", (1, 6, 8))
    long = _letters(tmp_path, monkeypatch, "fr", (1, 6, 12))

    assert short["Juin 2024"] > long["Juin 2024"]


def test_the_longest_month_takes_most_of_an_upright_film(tmp_path, monkeypatch):
    size = _letters(tmp_path, monkeypatch, "fr", (1, 6, 12))["Décembre 2024"]
    generator = TitleScreenGenerator(
        TitleScreenConfig(locale="fr", resolution_width=1080, resolution_height=1920),
        output_dir=tmp_path,
    )
    [december] = generator.in_one_size([generator.month_words(12, 2024, False)])
    words = standing_words(
        december.title, None, december.style, (1080, 1920), transfer=HdrTransfer.NONE
    )
    across = np.flatnonzero((words._plate[..., 3] > 250).any(axis=0))

    assert 0.83 < (across[-1] - across[0]) / 1080 < 0.86
    assert size == 111


def test_a_wide_film_keeps_its_months_as_large_as_the_style_says(tmp_path, monkeypatch):
    every = _letters(tmp_path, monkeypatch, "fr", range(1, 13), size=(1920, 1080))

    assert set(every.values()) == {108}
