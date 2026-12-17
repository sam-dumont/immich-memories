"""Where films take Flash: the music path, the pipeline, `doctor`, the capability check, the CLI."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from immich_memories.audio.generators import flash_environment
from immich_memories.audio.generators.ace_step_captions import (
    MOOD_STYLE_TESTS,
    STYLE_PROFILES,
    _key_root,
    build_ace_caption_structured,
    styles_for_mood,
)
from immich_memories.audio.generators.ace_step_model_choice import HostMemory
from immich_memories.audio.generators.ace_step_music_path import music_path_for
from immich_memories.audio.generators.flash_backend import FlashBackend
from immich_memories.audio.music_pipeline import _ace_step_generators
from immich_memories.audio.style_gate import StyleGate
from immich_memories.config.loader import Config
from immich_memories.preflight import CheckStatus
from immich_memories.preflight_music import check_music

# WHY: every place that measures the host, so no test reads the machine it runs on (a CI runner
# is a small Mac): the source, and the modules that imported it by name.
_MEASURE_HOST_SITES = (
    "immich_memories.audio.generators.ace_step_model_choice.measure_host",
    "immich_memories.audio.generators.ace_step_music_path.measure_host",
    "immich_memories.audio.generators.flash_backend.measure_host",
)


def _lib() -> Config:
    return Config(ace_step={"enabled": True, "mode": "lib"})


@pytest.fixture
def flash_installed(monkeypatch, tmp_path):
    # WHY: the checkout's .venv-flash and the weights are the install's state on disk.
    monkeypatch.setattr(flash_environment, "is_ready", lambda: True)
    monkeypatch.setattr(flash_environment, "flash_python", lambda: tmp_path / "python")
    host = HostMemory(unified_gib=128.0, chip="Apple M5 Max")
    for site in _MEASURE_HOST_SITES:
        monkeypatch.setattr(site, lambda: host)


def test_a_configured_mac_with_flash_installed_generates_with_flash(flash_installed):
    path = music_path_for(_lib().ace_step)

    assert path.generate and path.engine == "flash"


def test_the_pipeline_builds_the_flash_backend_for_such_a_host(flash_installed):
    generators, why_not = _ace_step_generators(_lib())

    assert generators and all(isinstance(g, FlashBackend) for g in generators)
    assert why_not == ""


def test_a_pinned_xl_variant_keeps_the_ace_step_backend(flash_installed, monkeypatch):
    # WHY: the pinned variant is "used as written"; the ACE-Step install is not under test.
    monkeypatch.setattr(
        "immich_memories.audio.generators.ace_step_isolated.isolated_python", lambda: None
    )
    config = Config(ace_step={"enabled": True, "mode": "lib", "model_variant": "xl-turbo"})

    generators, _ = _ace_step_generators(config)

    assert generators and generators[0].name.startswith("ACE-Step")


def test_doctor_says_flash_is_what_makes_the_music_and_names_the_credit(flash_installed):
    result = check_music(_lib())

    assert result.status is CheckStatus.OK
    assert "Flash" in result.message
    assert "ACE Music (https://acemusic.ai)" in (result.details or "")


def test_doctor_on_a_checkout_without_either_install_names_both_commands(monkeypatch):
    # WHY: this checkout's sibling environments are not under test.
    monkeypatch.setattr(flash_environment, "is_ready", lambda: False)
    monkeypatch.setattr("immich_memories.preflight_music.isolated_python", lambda: None)
    monkeypatch.setattr("immich_memories.preflight_music.is_ace_step_importable", lambda: False)

    result = check_music(_lib())

    assert result.status is CheckStatus.WARNING
    assert "flash" in (result.details or "").lower()


def test_the_capability_check_names_flash_when_films_take_it(flash_installed):
    from immich_memories.setup_capabilities import music_capabilities

    rows = music_capabilities(_lib())

    assert [row.name for row in rows] == ["Music source", "ACE Music V1 Flash"]
    assert "ACE Music V1 Flash" in rows[0].message


def test_the_local_capability_says_flash_is_installed_without_ace_step(flash_installed):
    from immich_memories.local_capabilities import local_capabilities

    music = next(row for row in local_capabilities(_lib()) if row.name == "Local music")

    assert music.status == "unverified" and "Flash" in music.message


def test_every_cli_help_and_version_names_ace_music_with_its_address():
    from immich_memories.cli import main

    runner = CliRunner()
    for args in (["--version"], ["--help"], ["version"]):
        output = runner.invoke(main, args).output
        assert "ACE Music (https://acemusic.ai)" in output, args


@pytest.mark.parametrize("style", ["triphop", "dnb"])
def test_the_two_styles_flash_added_have_a_caption_and_a_genre_word(style):
    result = build_ace_caption_structured("calm", style=style)

    assert STYLE_PROFILES[style].genre in result.caption
    assert result.style_key == style


def test_the_automatic_pool_gains_trip_hop_and_drum_and_bass_without_moving_other_weights():
    calm = styles_for_mood("calm")
    energetic = styles_for_mood("energetic", StyleGate(action=True))

    assert "triphop" in calm and "dnb" in energetic
    assert calm["piano"] == (5 + 1) / (6 + 2)
    assert MOOD_STYLE_TESTS["calm"]["piano"] == (5, 6)


def test_keys_of_the_cells_that_existed_before_do_not_move():
    assert _key_root("calm", "piano") == "G"
    assert _key_root("happy", "metal") == "A"
