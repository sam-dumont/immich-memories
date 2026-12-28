"""The effect switches: read from every source, and not offered while they change nothing."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from immich_memories.config import Config
from immich_memories.config.sources import describe_settings
from immich_memories.config.unsupported import UPCOMING

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from check_config_docs import schema_sections  # noqa: E402


def _shown(config, path, stored=()):
    return {
        entry.key: entry
        for entry in describe_settings(config, path=path, stored_keys=set(stored))
        if entry.key.startswith("effects.")
    }


def test_one_switch_turns_every_effect_on():
    effects = Config(effects={"enabled": True}).effects

    assert (effects.enabled, effects.combinations, effects.heavy) == (True, True, True)


def test_the_switches_read_the_environment_the_file_and_the_database(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("effects:\n  heavy: false\n")
    monkeypatch.setenv("IMMICH_MEMORIES_EFFECTS__COMBINATIONS", "false")

    config = Config.from_yaml(path, stored={"effects.enabled": False})

    effects = config.effects
    assert (effects.enabled, effects.combinations, effects.heavy) == (False, False, False)
    assert config.unknown_keys == ()
    shown = _shown(config, path, ["effects.enabled"])
    assert {key: entry.source for key, entry in shown.items()} == {
        "effects.enabled": "database",
        "effects.combinations": "env",
        "effects.heavy": "file",
        "effects.themes": "default",
    }


def test_a_switch_that_does_nothing_yet_is_offered_nowhere(tmp_path):
    offered = {"enabled", "heavy", "themes"}
    assert set(_shown(Config(), tmp_path / "config.yaml")) == {f"effects.{key}" for key in offered}
    section = schema_sections()["effects"]
    assert (section.fields, section.hidden) == (offered, {"combinations"})


def test_setting_one_is_not_reported_as_an_unsupported_key(tmp_path, caplog):
    path = tmp_path / "config.yaml"
    path.write_text("effects:\n  enabled: false\n  heavy: false\n")

    Config.from_yaml(path, stored={})

    assert "no longer supported" not in caplog.text


@pytest.mark.parametrize("key", sorted(UPCOMING))
def test_the_database_takes_a_switch_the_page_does_not_show_yet(tmp_path, monkeypatch, key):
    from immich_memories.config.loader import get_config, set_config
    from immich_memories.settings_edit import save_settings

    before = get_config()
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", f"sqlite:///{tmp_path / 'store.db'}")
    path = tmp_path / "config.yaml"
    path.write_text("")
    monkeypatch.setenv("IMMICH_MEMORIES_CONFIG", str(path))
    try:
        get_config(reload=True)
        section, field = key.split(".")
        assert getattr(getattr(save_settings({key: False}, path=path), section), field) is False
    finally:
        set_config(before)
