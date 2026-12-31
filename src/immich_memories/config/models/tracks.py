"""Where to look for recordings when making a film and on the folder timer."""

from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, Field, field_validator


class GarminConfig(BaseModel):
    """The owner's Garmin Connect Personal API key."""

    ENV_REFERENCE_FIELDS: ClassVar[frozenset[str]] = frozenset({"api_key"})
    api_key: str = Field(
        "",
        repr=False,
        exclude=True,
        description="Garmin Connect Personal API key for your own recordings",
    )

    expires_on: str = Field(
        "",
        description="Date the personal key expires (YYYY-MM-DD), for a reminder in the last week",
    )

    @field_validator("expires_on", mode="before")
    @classmethod
    def _expiry(cls, value: object) -> str:
        # YAML reads an unquoted ISO date as a date, env and Settings supply a string.
        if isinstance(value, date):
            return value.isoformat()
        if value:
            try:
                return date.fromisoformat(str(value)).isoformat()
            except ValueError:
                raise ValueError("use YYYY-MM-DD for the key expiry date") from None
        return ""

    @property
    def expires_soon(self) -> bool:
        """Garmin reports its key expiry on the creation screen, separately from access tokens."""
        next_week = date.today() + timedelta(days=7)
        return bool(self.expires_on) and date.fromisoformat(self.expires_on) <= next_week


class IntervalsConfig(BaseModel):
    """The owner's Intervals.icu key."""

    ENV_REFERENCE_FIELDS: ClassVar[frozenset[str]] = frozenset({"api_key"})
    api_key: str = Field(
        "",
        repr=False,
        exclude=True,
        description="Intervals.icu personal API key for your own recordings",
    )


class TracksConfig(BaseModel):
    """Recordings of a watch, a bike computer or a phone."""

    garmin: GarminConfig = Field(default_factory=GarminConfig)
    intervals: IntervalsConfig = Field(default_factory=IntervalsConfig)
    folders: list[str] = Field(
        default_factory=list,
        description=(
            "More folders with GPX, TCX or FIT files, such as a mounted share. Folders inside "
            "them count too. The app only reads them"
        ),
    )
    scan_minutes: int = Field(
        default=10,
        ge=0,
        le=1440,
        description=(
            "While the web app runs, it looks for new, changed and deleted track files this many "
            "minutes after the last look; 0 turns that off"
        ),
    )

    @field_validator("folders")
    @classmethod
    def _check_folders(cls, value: list[str]) -> list[str]:
        folders = [entry.strip() for entry in value if entry.strip()]
        paths = [_path(entry) for entry in folders]
        for path in paths:
            if not path.is_absolute():
                raise ValueError("a track folder is a full path, such as /tracks")
            if path == Path(path.anchor):
                raise ValueError("a track folder can't be the whole disk")
            if _overlap(path, _own_folder()):
                raise ValueError(
                    "a track folder can't be the app's own tracks folder, or a folder inside or "
                    "around it: that one is always read"
                )
        for number, path in enumerate(paths):
            if any(_overlap(path, other) for other in paths[:number]):
                raise ValueError("a track folder is in the list twice, or inside another one")
        return folders

    @property
    def folder_paths(self) -> list[Path]:
        """The folders with `~` expanded."""
        return [_path(entry) for entry in self.folders]


# WHY the words of the path only: asking the disk about a share that hangs would hang every
# load of the config.
def _path(entry: str) -> Path:
    return Path(os.path.normpath(Path(entry).expanduser()))


def _overlap(one: Path, other: Path) -> bool:
    return one.is_relative_to(other) or other.is_relative_to(one)


def _own_folder() -> Path:
    from immich_memories.config.loader import config_state_dir

    return _path(str(config_state_dir() / "tracks"))
