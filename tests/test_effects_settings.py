"""The one setting for effects: read from every source, off unless somebody asks."""

from __future__ import annotations

import pytest

from immich_memories.config import Config
from immich_memories.config.sources import describe_settings


def _read(tmp_path, text, stored=None):
    path = tmp_path / "config.yaml"
    path.write_text(text)
    return Config.from_yaml(path, stored=stored or {}), path


def test_a_film_has_no_effects_unless_somebody_asks():
    assert not Config().effects.enabled


@pytest.mark.parametrize(
    ("text", "level"),
    # A bare `off` is a boolean to YAML.
    [("off", "off"), ("'off'", "off"), ("auto", "auto"), ("light", "light"), ("heavy", "heavy")],
)
def test_the_level_is_read_from_the_file(tmp_path, text, level):
    config, _ = _read(tmp_path, f"effects:\n  level: {text}\n")

    assert config.effects.level == level
    assert config.effects.enabled is (level != "off")


@pytest.mark.parametrize("text", ["on", "gpu", "3"])
def test_another_word_leaves_effects_off_and_the_log_says_so(tmp_path, caplog, text):
    config, _ = _read(tmp_path, f"effects:\n  level: {text}\n")

    assert not config.effects.enabled
    assert "effects.level" in caplog.text


def test_the_environment_goes_before_the_database_and_each_is_named(tmp_path, monkeypatch):
    config, path = _read(tmp_path, "", {"effects.level": "light"})
    assert config.effects.level == "light"
    [shown] = [
        row
        for row in describe_settings(config, path=path, stored_keys={"effects.level"})
        if row.key.startswith("effects.")
    ]
    assert (shown.key, shown.source) == ("effects.level", "database")

    monkeypatch.setenv("IMMICH_MEMORIES_EFFECTS__LEVEL", "medium")
    assert _read(tmp_path, "", {"effects.level": "light"})[0].effects.level == "medium"


def test_the_switches_of_the_first_candidates_are_unknown_settings(tmp_path):
    config, _ = _read(tmp_path, "effects:\n  enabled: true\n  heavy: false\n")

    assert set(config.unknown_keys) == {
        "file: effects.enabled",
        "file: effects.heavy",
    }
    assert not config.effects.enabled


def test_the_database_takes_a_level(tmp_path, monkeypatch):
    from immich_memories.config.loader import get_config, set_config
    from immich_memories.settings_edit import save_settings

    before = get_config()
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", f"sqlite:///{tmp_path / 'store.db'}")
    path = tmp_path / "config.yaml"
    path.write_text("")
    monkeypatch.setenv("IMMICH_MEMORIES_CONFIG", str(path))
    try:
        get_config(reload=True)
        assert save_settings({"effects.level": "auto"}, path=path).effects.level == "auto"
    finally:
        set_config(before)
