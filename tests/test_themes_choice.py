"""One film's own choice of themes: over the settings, from the terminal and the page, and filed
as a film of its own beside the usual one."""

from __future__ import annotations

from datetime import date

import pytest

from immich_memories.cli.generate_resolution import with_themes_choice
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams, build_memory_key
from immich_memories.web.brief import CutBrief


def _key(tmp_path, preset):
    return build_memory_key(
        GenerationParams(
            clips=[],
            output_path=tmp_path / "film.mp4",
            config=Config(),
            memory_type="monthly_highlights",
            date_start=date(2030, 5, 1),
            date_end=date(2030, 5, 31),
            memory_preset_params=preset or {},
        )
    )


@pytest.mark.parametrize("usual", [True, False])
def test_a_film_with_the_other_choice_has_a_name_of_its_own(tmp_path, usual):
    config = Config(effects={"enabled": True, "themes": usual})
    plain = _key(tmp_path, with_themes_choice(config, None, {"year": 2030}))
    same = _key(tmp_path, with_themes_choice(config, usual, {"year": 2030}))
    preset = with_themes_choice(config, not usual, {"year": 2030})

    assert config.effects.themes is not usual
    assert preset == {"year": 2030, "themes": not usual}
    assert same == plain != _key(tmp_path, preset)


def test_without_effects_the_choice_changes_nothing_and_says_so(caplog):
    config = Config(effects={"enabled": False})

    assert with_themes_choice(config, False, {"year": 2030}) == {"year": 2030}
    assert config.effects.themes
    assert "effects.enabled" in caplog.text


@pytest.mark.parametrize(
    ("chosen", "flags"), [(None, []), (True, ["--themes"]), (False, ["--no-themes"])]
)
def test_the_page_asks_for_it_with_the_same_flag(chosen, flags):
    brief = CutBrief(memory_type="monthly_highlights", themes=chosen)

    assert [flag for flag in brief.flags() if "themes" in flag] == flags
