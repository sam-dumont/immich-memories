"""What the trip map intro and its pins are actually given (#498).

The trip path builds its own title from a template and renders its own map.
Both were reading fewer inputs than the pipeline had already computed: the
curated title never reached the most prominent screen in the video, and the
pins were drawn without the names sitting next to the coordinates.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_settings import build_title_settings
from immich_memories.processing.assembly_config import AssemblyClip


def _trip_params(**overrides) -> GenerationParams:
    base = {
        "clips": [],
        "output_path": Path("/tmp/trip.mp4"),
        "config": Config(),
        "memory_type": "trip",
        "date_start": date(2025, 7, 1),
        "date_end": date(2025, 7, 14),
        "memory_preset_params": {
            "location_name": "Spain",
            "trip_start": date(2025, 7, 1),
            "trip_end": date(2025, 7, 14),
        },
    }
    base.update(overrides)
    return GenerationParams(**base)


def test_a_curated_title_reaches_the_trip_map_intro() -> None:
    """The map intro is the most prominent screen; it must not show the template.

    Every other memory type honours `title` — the LLM's suggestion, or whatever
    the user typed over it. The trip map read `trip_title_text`, which is built
    from the preset params, so a curated title was computed, stored and then
    ignored on the one screen a viewer is guaranteed to see.
    """
    settings = build_title_settings(_trip_params(title="Two Weeks in Spain"), Config(), [])

    assert settings is not None
    assert settings.trip_title_text == "Two Weeks in Spain"


def test_without_a_curated_title_the_template_still_wins() -> None:
    settings = build_title_settings(_trip_params(), Config(), [])

    assert settings is not None
    assert settings.trip_title_text
    assert "SPAIN" in settings.trip_title_text.upper()


def test_trip_template_uses_the_caption_language_and_inclusive_days() -> None:
    """The country is read in the film's language too, not left in English."""
    config = Config()
    config.title_screens.locale = "fr"
    settings = build_title_settings(_trip_params(config=config), config, [])

    assert settings is not None
    assert settings.trip_title_text == "DEUX SEMAINES EN ESPAGNE, JUILLET 2025"


def _gps_clip(lat: float, lon: float, name: str | None) -> AssemblyClip:
    return AssemblyClip(
        path=Path("/fake/clip.mp4"), duration=3.0, latitude=lat, longitude=lon, location_name=name
    )


def test_pin_names_line_up_with_the_pins_they_label() -> None:
    """The renderer draws labels by index, so a shifted list mislabels the map.

    Coordinates are de-duplicated on a rounded key, so the names have to be
    de-duplicated by the same rule or the two lists drift apart and every pin
    after the first duplicate is captioned with somebody else's city.
    """
    config = Config()
    config.network.map_tiles = True  # the pins only exist for a map
    settings = build_title_settings(
        _trip_params(config=config),
        config,
        [
            _gps_clip(48.8566, 2.3522, "Paris"),
            _gps_clip(48.8566, 2.3522, "Paris"),
            _gps_clip(51.5074, -0.1278, "London"),
        ],
    )

    assert settings is not None
    assert settings.trip_locations is not None
    assert len(settings.trip_location_names) == len(settings.trip_locations)
    assert settings.trip_location_names == ["Paris", "London"]


def test_a_pin_with_no_known_place_is_left_off_without_shifting_the_labels() -> None:
    """An unnamed dot tells the viewer nothing; dropping it must keep names on their pins."""
    settings = build_title_settings(
        _trip_params(),
        Config(),
        [_gps_clip(48.8566, 2.3522, None), _gps_clip(51.5074, -0.1278, "London")],
    )

    assert settings is not None
    assert settings.trip_location_names == ["London"]
