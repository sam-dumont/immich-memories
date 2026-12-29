"""A film keeps its title style: "auto" picks one per film, not one per render."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from immich_memories.generate_render import anonymized_params
from immich_memories.generate_saved_cut import CutRenderRequest
from immich_memories.generate_settings import build_title_settings
from immich_memories.processing.assembly_config import (
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.ffmpeg_prober import FFmpegProber
from immich_memories.processing.title_inserter import TitleInserter
from immich_memories.titles.generator import TitleScreenGenerator
from tests.test_generate_saved_cut import RUN, _render
from tests.test_revision_render import cut  # noqa: F401 - the saved-cut fixture

# Without a mood "auto" picks a preset, with one it picks the colours of that mood.
MOODS = pytest.mark.parametrize("mood", [None, "happy"])


def _style(params, tmp_path, mood):
    """The style the render of these params draws its titles in."""
    settings = AssemblySettings(encoding_plan=standalone_assembly_encoding_plan())
    inserter = TitleInserter(settings, FFmpegProber(settings))
    config = inserter._build_title_config(
        build_title_settings(params, params.config, []), 1280, 720, 30
    )
    return TitleScreenGenerator(config, mood=mood, output_dir=tmp_path).style


def _looks(styles) -> set:
    return {(s.name, s.text_color, s.accent_color, tuple(s.background_colors)) for s in styles}


@MOODS
@pytest.mark.parametrize("key", ["monthly_highlights:2020-01-01:2020-01-31:", None])
def test_every_render_of_a_saved_cut_draws_the_same_style(
    cut,  # noqa: F811
    monkeypatch,
    tmp_path,
    mood,
    key,
):
    # A cut saved before runs kept their key has none, and renders the same way each time too.
    params, attempt = cut
    run = replace(RUN, memory_key=key)

    styles = [
        _style(_render(params, attempt, monkeypatch, CutRenderRequest(), run), tmp_path, mood)
        for _ in range(12)
    ]

    assert len(_looks(styles)) == 1


@MOODS
def test_a_film_and_its_re_render_share_the_style(cut, monkeypatch, tmp_path, mood):  # noqa: F811
    from immich_memories.generate import build_memory_key

    params, attempt = cut
    for month in range(1, 13):
        params.memory_type, params.person_name = "person_spotlight", "Alex Example"
        params.date_start, params.date_end = date(2020, month, 1), date(2020, month, 28)
        run = replace(
            RUN,
            memory_type=params.memory_type,
            person_name=params.person_name,
            date_range_start=params.date_start,
            date_range_end=params.date_end,
            memory_key=build_memory_key(params),
        )

        again = _render(params, attempt, monkeypatch, CutRenderRequest(), run)

        style = _style(params, tmp_path, mood)
        assert _style(again, tmp_path, mood) == style
        # Privacy mode swaps the names, not the look.
        assert _style(anonymized_params(params), tmp_path, mood) == style


@MOODS
def test_other_films_still_get_other_styles(cut, tmp_path, mood):  # noqa: F811
    params, _ = cut
    films = [
        replace(params, date_start=date(year, 1, 1), date_end=date(year, 12, 31))
        for year in range(2000, 2025)
    ]

    assert len(_looks(_style(film, tmp_path, mood) for film in films)) > 2


def test_a_film_without_dates_goes_by_its_pictures(cut, tmp_path):  # noqa: F811
    params, _ = cut
    params = replace(params, date_start=None, date_end=None, memory_key_override=None)
    films = [replace(params, clips=params.clips[at:]) for at in range(len(params.clips))]

    looks = [_looks([_style(film, tmp_path, None) for _ in range(6)]) for film in films]

    assert all(len(look) == 1 for look in looks)
