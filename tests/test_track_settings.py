"""`tracks.folders`: which folders are accepted, decided without a look at the disk."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from immich_memories.config.loader import Config, config_state_dir, get_config, set_config
from immich_memories.config.models.tracks import TracksConfig


def test_folders_that_are_not_there_are_accepted_and_home_is_written_out():
    setting = TracksConfig(folders=[" /srv/tracks/ ", "~/watch", ""])

    assert setting.folders == ["/srv/tracks/", "~/watch"]
    assert setting.folder_paths == [Path("/srv/tracks"), Path.home() / "watch"]


@pytest.mark.parametrize(
    ("folders", "reason"),
    [
        (["tracks"], "full path"),
        (["/"], "whole disk"),
        (["/srv/../"], "whole disk"),
        (["/srv/tracks", "/srv/tracks/2024"], "twice, or inside"),
        (["/srv/tracks", "/srv/tracks/"], "twice, or inside"),
    ],
)
def test_a_folder_that_can_not_be_right_is_refused_with_the_reason(folders, reason):
    with pytest.raises(ValidationError, match=reason):
        TracksConfig(folders=folders)


@pytest.mark.parametrize("where", [".", "tracks", "tracks/2024"])
def test_the_app_s_own_folder_is_not_also_a_read_only_one(where):
    with pytest.raises(ValidationError, match="always read"):
        TracksConfig(folders=[str(config_state_dir() / where)])


def test_the_environment_names_folders(monkeypatch):
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__FOLDERS", '["/tracks", "/more"]')
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__SCAN_MINUTES", "0")
    set_config(None)
    try:
        assert get_config().tracks == TracksConfig(folders=["/tracks", "/more"], scan_minutes=0)
    finally:
        set_config(None)


def test_a_config_without_the_section_reads_only_the_app_s_own_folder():
    assert Config().tracks.folder_paths == []
