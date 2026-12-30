"""Settings a newer version left behind don't stop this one, except where a default could loosen something."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner
from pydantic import ValidationError

from immich_memories.config.load_warnings import config_warnings
from immich_memories.config.loader import Config
from immich_memories.db import StoreLocation, open_store
from immich_memories.settings_store import SettingsStore


def _write(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def test_a_section_from_a_newer_version_is_named_and_ignored(tmp_path: Path) -> None:
    path = _write(tmp_path, {"holograms": {"enabled": True}, "photos": {"duration": 3.0}})

    assert Config.from_yaml(path).photos.duration == 3.0
    assert "Ignoring unknown config key file: holograms" in config_warnings(path)


def test_a_section_under_advanced_is_ignored_too(tmp_path: Path) -> None:
    path = _write(tmp_path, {"advanced": {"smells": {"folders": ["${NOT_SET_ANYWHERE}"]}}})

    assert "Ignoring unknown config key file: smells" in config_warnings(path)


@pytest.mark.parametrize(
    ("written", "warning"),
    [
        ({"titel_screens": {}}, "file: titel_screens (did you mean title_screens?)"),
        ({"hologram": {}}, "file: hologram"),
        ({"photos": {"photo": 1}}, "file: photos.photo"),
    ],
)
def test_a_misspelt_section_is_named_with_the_one_it_looks_like(
    tmp_path: Path, written: dict, warning: str
) -> None:
    assert f"Ignoring unknown config key {warning}" in config_warnings(_write(tmp_path, written))


@pytest.mark.parametrize(
    ("section", "key", "newer", "default"),
    [
        ("defaults", "scale_mode", "of-a-newer-version", "blur"),
        ("title_screens", "fade_color", "of-a-newer-version", "blur"),
        ("hardware", "backend", "of-a-newer-version", "auto"),
    ],
)
def test_a_choice_from_a_newer_version_falls_back_to_the_default(
    tmp_path: Path, section: str, key: str, newer: str, default: str
) -> None:
    path = _write(tmp_path, {section: {key: newer}, "photos": {"duration": 3.0}})

    config = Config.from_yaml(path)

    assert getattr(getattr(config, section), key) == default
    assert config.photos.duration == 3.0
    named = [text for text in config_warnings(path) if f"{section}.{key}" in text]
    assert len(named) == 1
    # Keys are named, values never are.
    assert newer not in named[0].split()


def test_several_newer_choices_are_each_named(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        {
            "defaults": {"scale_mode": "of-a-newer-version"},
            "title_screens": {"fade_color": "of-a-newer-version"},
        },
    )

    text = "\n".join(config_warnings(path))
    assert "defaults.scale_mode" in text
    assert "title_screens.fade_color" in text


def test_a_newer_choice_in_the_environment_is_ignored(tmp_path: Path, monkeypatch) -> None:
    with monkeypatch.context() as environment:
        environment.setenv("IMMICH_MEMORIES_DEFAULTS__SCALE_MODE", "of-a-newer-version")
        config = Config.from_yaml(_write(tmp_path, {}))

    assert config.defaults.scale_mode == "blur"


def test_what_a_newer_version_saved_in_settings_is_ignored(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    url = f"sqlite:///{tmp_path / 'store.db'}"
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", url)
    SettingsStore(open_store(location=StoreLocation(url=url)), None).save(
        {
            "holograms.enabled": True,
            "defaults.scale_mode": "of-a-newer-version",
            "photos.duration": 3.0,
        }
    )

    with caplog.at_level(logging.WARNING):
        config = Config.from_yaml(_write(tmp_path, {}))

    assert (config.defaults.scale_mode, config.photos.duration) == ("blur", 3.0)
    assert "Ignoring unknown config key Settings: holograms" in caplog.text
    assert "defaults.scale_mode" in caplog.text


@pytest.mark.parametrize(
    "data",
    [
        {"advanced": {"auth": {"provider": "passkey"}}},
        {"advanced": {"auth": {"second_factor": True}}},
        {"defaults": {"sharing": "only-me"}},
        {"advanced": {"llm": {"provider": "another-company"}}},
    ],
)
def test_security_and_privacy_settings_still_stop(tmp_path: Path, data: dict) -> None:
    from immich_memories.cli import main

    path = _write(tmp_path, data)
    with pytest.raises(ValidationError):
        Config.from_yaml(path)

    result = CliRunner().invoke(main, ["-c", str(path), "config", "show"])

    assert result.exit_code == 1
    assert "security or privacy" in " ".join(result.output.split())
    for value in ("passkey", "only-me", "another-company"):
        assert value not in result.output


def test_a_mistake_is_still_a_mistake(tmp_path: Path) -> None:
    """A number out of range isn't something a newer version knows and this one doesn't."""
    with pytest.raises(ValidationError):
        Config.from_yaml(_write(tmp_path, {"defaults": {"transition_duration": -999}}))
    with pytest.raises(ValidationError):
        Config.from_yaml(
            _write(
                tmp_path,
                {"defaults": {"transition_duration": -999, "scale_mode": "of-a-newer-version"}},
            )
        )


def test_code_that_builds_a_config_is_still_held_to_the_known_keys() -> None:
    with pytest.raises(ValidationError):
        Config(holograms={"enabled": True})  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        Config(defaults={"scale_mode": "of-a-newer-version"})  # type: ignore[arg-type]


def test_the_warnings_name_no_value(tmp_path: Path) -> None:
    path = _write(tmp_path, {"holograms": {"token": "synthetic-secret-value"}})

    assert "synthetic-secret-value" not in json.dumps(config_warnings(path))
