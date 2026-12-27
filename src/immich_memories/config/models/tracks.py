"""Which folders of GPX, TCX and FIT files are read besides the app's own, and how often."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field, field_validator


class TracksConfig(BaseModel):
    """Recordings of a watch, a bike computer or a phone."""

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
