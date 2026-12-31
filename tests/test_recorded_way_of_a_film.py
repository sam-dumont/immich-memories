"""Which films are given the recorded way of their trip, and that an error in it stops none."""

from pathlib import Path

import pytest

from immich_memories import generate_film_effects
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_settings import recorded_way
from immich_memories.processing.assembly_config import TitleScreenSettings
from tests.test_trip_way import _NINE, _recorded, _trip

_WAY = _trip(_recorded(_NINE, 2, 4.0, 4.2))


def _params(folder: Path, *, effects: bool = True, **changes) -> GenerationParams:
    config = Config()
    config.effects.level = "auto" if effects else "off"
    return GenerationParams(
        clips=[],
        output_path=folder / "film.mp4",
        config=config,
        editorial_attempt_dir=folder,
        **changes,
    )


def _titles(**changes) -> TitleScreenSettings:
    return TitleScreenSettings(**{"memory_type": "trip", "map_tiles": True} | changes)


@pytest.fixture(autouse=True)
def read(monkeypatch) -> list[Path]:
    """The folders a way was read from."""
    folders: list[Path] = []
    # WHY: reads the owner's track library
    monkeypatch.setattr(
        generate_film_effects,
        "routes_of",
        lambda params: folders.append(params.editorial_attempt_dir) or _WAY.routes,
    )
    return folders


def test_a_trip_with_effects_and_maps_reads_its_way(tmp_path, read) -> None:
    assert recorded_way(_params(tmp_path), _titles()) == _WAY
    assert read == [tmp_path]


@pytest.mark.parametrize(
    ("film", "titles"),
    [
        ({"effects": False}, {}),
        ({"privacy_mode": True}, {}),
        ({}, {"map_tiles": False}),
        ({}, {"memory_type": "monthly_highlights"}),
    ],
    ids=["effects off", "privacy mode", "maps off", "no trip"],
)
def test_no_other_film_reads_where_anybody_was(tmp_path, read, film, titles) -> None:
    assert recorded_way(_params(tmp_path, **film), _titles(**titles)) is None
    assert read == []


def test_a_way_that_cannot_be_read_stops_no_film(tmp_path, monkeypatch, caplog) -> None:
    def broken(_params):
        raise RuntimeError("near 50.123, 4.567")

    monkeypatch.setattr(generate_film_effects, "routes_of", broken)

    assert recorded_way(_params(tmp_path), _titles()) is None
    assert "RuntimeError" in caplog.text and "50.123" not in caplog.text
