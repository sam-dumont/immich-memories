"""Nothing outside the user's own servers is contacted unless the config says so."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from immich_memories.api.models import Asset, AssetType, ExifInfo
from immich_memories.config import Config
from immich_memories.config.models.network import (
    GROUND_HEIGHTS_HOST,
    GROUND_LAND_HOSTS,
    MAP_TILE_HOST,
    NetworkConfig,
)


def _config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str = "") -> Config:
    # WHY: the loader resolves paths and defaults against the user's home, so a
    # real ~/.immich-memories would decide what this test sees.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    path = tmp_path / "config.yaml"
    path.write_text(body)
    return Config.from_yaml(path)


def _asset(day: int, lat: float, lon: float, city: str, country: str) -> Asset:
    stamp = datetime(2024, 6, day, 12, 0, tzinfo=UTC)
    return Asset(
        id=f"asset-{day}",
        type=AssetType.IMAGE,
        fileCreatedAt=stamp,
        fileModifiedAt=stamp,
        updatedAt=stamp,
        exifInfo=ExifInfo(latitude=lat, longitude=lon, city=city, country=country),
    )


# A public landmark, well away from anybody's home: the Colosseum.
_ROME = [_asset(day, 41.89, 12.49, "Rome", "Italy") for day in (10, 11, 12, 13)]
_PARIS = (48.86, 2.35)


def _refuse(*_args: object, **_kwargs: object) -> str | None:
    raise AssertionError("this run must not have contacted an outside host")


def _offline(*_args: object, **_kwargs: object) -> str | None:
    raise ValueError("no route to host")


class TestNetworkSwitches:
    """The opt-in switches and their defaults."""

    def test_every_switch_is_off_in_a_fresh_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = _config(tmp_path, monkeypatch)
        assert not config.network.geocoding
        assert not config.network.map_tiles
        assert config.network.event_search == "off"
        assert not config.network.overpass_url
        assert not config.network.overpass_fallback_url
        assert not config.title_screens.llm_titles

    def test_title_review_keeps_external_publication_off(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from immich_memories.preflight_network import outside_call_checks

        monkeypatch.setenv("IMMICH_MEMORIES_NETWORK__GEOCODING", "true")
        monkeypatch.setenv("IMMICH_MEMORIES_NETWORK__EVENT_SEARCH", "duckduckgo")
        monkeypatch.setenv(
            "IMMICH_MEMORIES_NETWORK__OVERPASS_URL", "https://roads.example/api/interpreter"
        )
        monkeypatch.setenv("IMMICH_MEMORIES_TITLE_SCREENS__LLM_TITLES", "true")
        config = _config(tmp_path, monkeypatch, "network:\n  map_tiles: true\n")
        assert config.title_screens.llm_titles
        assert config.network.geocoding
        assert config.network.event_search == "duckduckgo"
        assert config.network.overpass_url == "https://roads.example/api/interpreter"
        assert config.network.map_tiles
        assert any("roads.example" in row.message for row in outside_call_checks(config))
        assert not config.upload.enabled
        assert not config.notifications.enabled
        assert not config.automation.enabled
        assert not config.automation.upload_to_immich

    def test_the_section_is_tier_one(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        config = _config(tmp_path, monkeypatch, "network:\n  geocoding: true\n")
        assert config.network.geocoding is True


class TestTripNamingStaysOffline:
    """A default run names its trips from EXIF and asks nobody."""

    def test_no_geocoder_means_the_name_comes_from_exif(self) -> None:
        from immich_memories.analysis.places.trip_detection import detect_trips

        trips = detect_trips(_ROME, *_PARIS)

        assert [trip.location_name for trip in trips] == ["Rome, Italy"]

    def test_an_injected_geocoder_names_the_trip(self) -> None:
        from immich_memories.analysis.places.trip_detection import detect_trips

        trips = detect_trips(_ROME, *_PARIS, geocoder=lambda *_a, **_k: "Lazio, Italy")

        assert [trip.location_name for trip in trips] == ["Lazio, Italy"]

    def test_the_switch_decides_whether_a_geocoder_exists(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from immich_memories.analysis.places.trip_detection import geocoder_for

        assert geocoder_for(_config(tmp_path, monkeypatch)) is None
        allowed = _config(tmp_path, monkeypatch, "network:\n  geocoding: true\n")
        allowed.database.url = f"sqlite:///{tmp_path / 'store.db'}"
        assert geocoder_for(allowed) is not None

    def test_a_trip_is_named_once_and_read_back_from_the_store(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[tuple[float, float]] = []

        def nominatim(latitude: float, longitude: float) -> dict[str, str]:
            asked.append((latitude, longitude))
            return {"city": "Roma", "state": "Lazio", "country": "Italia"}

        # WHY: Nominatim is the outside host; this answers for it and counts the requests.
        monkeypatch.setattr(
            "immich_memories.analysis.places.geocoder.nominatim_fetch",
            lambda *_a, **_k: nominatim,
        )
        from immich_memories.analysis.places.trip_detection import detect_trips, geocoder_for

        config = _config(tmp_path, monkeypatch, "network:\n  geocoding: true\n")
        config.database.url = f"sqlite:///{tmp_path / 'store.db'}"
        first = detect_trips(_ROME, *_PARIS, geocoder=geocoder_for(config))
        again = detect_trips(_ROME, *_PARIS, geocoder=geocoder_for(config))

        from immich_memories.i18n_places import localise_place

        # Keep the source country canonical until title formatting selects its language.
        assert [localise_place(trip.location_name, "it") for trip in first + again] == [
            "Roma, Italia"
        ] * 2
        assert asked == [(41.89, 12.49)]
        assert all(asset.exif_info.place_name is None for asset in _ROME)

    def test_year_discovery_passes_nothing_through_when_it_is_off(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # WHY: Nominatim is the outside host under test; this stands in for it so
        # a regression that reaches the network fails loudly instead of quietly.
        monkeypatch.setattr("immich_memories.analysis.places.geocoder.nominatim_fetch", _refuse)
        from immich_memories.analysis.sources.trip_discovery import discover_year_trips
        from immich_memories.config.models.automation import TripsConfig

        class _Client:
            def get_assets_for_date_range(self, _range: object) -> list[Asset]:
                return _ROME

        config = TripsConfig(homebase_latitude=_PARIS[0], homebase_longitude=_PARIS[1])
        trips = discover_year_trips(_Client(), config, 2024)  # type: ignore[arg-type]

        assert [trip.location_name for trip in trips] == ["Rome, Italy"]


class TestPreflightNamesTheHosts:
    """Preflight says which outside hosts a run may reach, and nothing when none."""

    def test_silent_when_every_switch_is_off(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from immich_memories.preflight_network import outside_call_checks

        assert outside_call_checks(_config(tmp_path, monkeypatch)) == []

    def test_one_row_per_enabled_switch_naming_its_host(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from immich_memories.preflight_network import outside_call_checks

        config = _config(
            tmp_path,
            monkeypatch,
            "network:\n  geocoding: true\n  map_tiles: true\n",
        )
        messages = [check.message for check in outside_call_checks(config)]

        assert len(messages) == 3
        # Exact rows, not substring probes: a bare host substring cannot stand in
        # for a URL check (CodeQL py/incomplete-url-substring-sanitization).
        assert (
            "nominatim.openstreetmap.org will be contacted for district, trip and "
            "place names in the film's language"
        ) in messages
        assert (
            "server.arcgisonline.com will be contacted for the trip fly-over, "
            "the static map and the moves between places"
        ) in messages
        assert (
            "s3.amazonaws.com, esa-worldcover.s3.eu-central-1.amazonaws.com, "
            "esa-worldcover-s2.s3.eu-central-1.amazonaws.com will be contacted for "
            "the hills, woods and waters under a film's maps"
        ) in messages

    def test_a_self_hosted_geocoder_is_the_host_named(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from immich_memories.preflight_network import outside_call_checks

        config = _config(
            tmp_path,
            monkeypatch,
            "network:\n  geocoding: true\n  geocoding_url: http://nominatim.lan:8080\n",
        )

        assert [check.message for check in outside_call_checks(config)] == [
            "http://nominatim.lan:8080 will be contacted for district, trip and place names "
            "in the film's language"
        ]

    def test_a_road_server_is_named_only_while_maps_may_use_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from immich_memories.preflight_network import outside_call_checks

        address = (
            "network:\n  overpass_url: http://roads.lan/api/interpreter\n"
            "  overpass_fallback_url: https://backup.invalid/api/interpreter?key=private\n"
        )
        assert outside_call_checks(_config(tmp_path, monkeypatch, address)) == []
        rows = outside_call_checks(_config(tmp_path, monkeypatch, address + "  map_tiles: true\n"))
        assert rows[-2].message == (
            "http://roads.lan/api/interpreter will be contacted for the surface of the "
            "roads on a route"
        )
        assert rows[-1].name == "Outside call: overpass_fallback_url"
        assert "backup.invalid" in rows[-1].message
        assert "key=private" not in rows[-1].message


class TestTitleFontsComeFromTheWheel:
    """A fresh install renders titles with the bundled family and no CDN."""

    def test_the_kernel_renderer_finds_the_bundled_montserrat(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # WHY: httpx is the only way out of this process; a client that raises
        # proves the bundled file is found without any host.
        monkeypatch.setattr("httpx.Client", _refuse)
        monkeypatch.setenv("HOME", str(tmp_path))
        from immich_memories.titles.fonts import get_system_font

        path = Path(get_system_font("Montserrat"))

        assert path.exists()
        assert path.parent.parent.name == "bundled_fonts"

    def test_the_maps_find_their_bundled_font(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Loaded first: the module makes its tile client, which contacts nobody by itself.
        from immich_memories.titles.map_title import map_font

        # WHY: same transport, same reason: the map's labels used to download it.
        monkeypatch.setattr("httpx.Client", _refuse)
        monkeypatch.setenv("HOME", str(tmp_path))

        font = map_font(24)

        assert Path(getattr(font, "path", "")).parent.parent.name == "bundled_fonts"

    def test_a_script_the_install_lacks_renders_without_a_download(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # WHY: httpx.get is how `titles fonts --install` fetches; a render must never reach it.
        monkeypatch.setattr("httpx.get", _refuse)
        monkeypatch.setenv("IMMICH_MEMORIES_FONTS_DIR", str(tmp_path / "empty"))
        from PIL import Image, ImageDraw

        from immich_memories.titles.font_chain import title_font
        from immich_memories.titles.fonts import bundled_font_path

        font = title_font(bundled_font_path("Montserrat", "Bold"), 40, bold=True)
        ImageDraw.Draw(Image.new("L", (400, 80))).text((0, 0), "Crète · ירושלים", font=font)

    def test_bundled_weights_are_reported_exactly(self) -> None:
        from immich_memories.titles.fonts import bundled_font_path

        assert bundled_font_path("Montserrat", "Bold") is not None
        assert bundled_font_path("Outfit", "Bold") is None
        assert bundled_font_path("Helvetica", "Regular") is None


class TestMapTilesAreOptIn:
    """With tiles off a trip opens on its title card and location cards go plain."""

    def _title_settings(self, map_tiles: bool):
        from immich_memories.processing.assembly_config import TitleScreenSettings

        return TitleScreenSettings(
            memory_type="trip",
            map_tiles=map_tiles,
            trip_locations=[(41.89, 12.49)],
            trip_title_text="A WEEK IN ROME, SUMMER 2024",
        )

    def test_the_trip_opens_on_a_card_carrying_the_trip_title(self) -> None:
        from immich_memories.generate_settings import apply_map_tile_policy

        settings = apply_map_tile_policy(self._title_settings(map_tiles=False))

        assert settings.trip_locations is None
        assert settings.title_override == "A WEEK IN ROME, SUMMER 2024"

    def test_the_fly_over_survives_when_tiles_are_allowed(self) -> None:
        from immich_memories.generate_settings import apply_map_tile_policy

        settings = apply_map_tile_policy(self._title_settings(map_tiles=True))

        assert settings.trip_locations == [(41.89, 12.49)]
        assert settings.title_override is None

    def test_the_fly_over_degrades_instead_of_raising_when_tiles_refuse(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # WHY: server.arcgisonline.com is the outside host; this stands in for a
        # box that cannot reach it, which used to take the whole render down.
        monkeypatch.setattr("immich_memories.titles.map_view.CachedStaticMap.render", _offline)
        from immich_memories.titles.map_view import seen_from_above

        frame = seen_from_above(41.89, 12.49, 9.0, 64, 48)

        assert frame.size == (64, 48)


class TestTheGroundOfAMapNamesItsHosts:
    """Whoever switches the map tiles on can read, in every place, which hosts that means."""

    HOSTS = (MAP_TILE_HOST, GROUND_HEIGHTS_HOST, *GROUND_LAND_HOSTS)

    @pytest.mark.parametrize(
        "page",
        [
            "docs-site/docs/reference/output-rendering.md",
            "docs-site/docs/run/reference/privacy-egress.md",
            "examples/config.example.yaml",
            "deploy/terraform/variables.tf",
            "docs-site/docs/make/track-files.md",
            "web/src/lib/TrackFiles.svelte",
        ],
    )
    def test_every_page_names_every_host(self, page: str) -> None:
        text = (Path(__file__).parents[1] / page).read_text(encoding="utf-8")
        assert [host for host in self.HOSTS if host not in text] == []

    def test_the_setting_names_every_host(self) -> None:
        said = NetworkConfig.model_fields["map_tiles"].description or ""
        assert [host for host in self.HOSTS if host not in said] == []


class TestFontFallbacksWithoutTheCdn:
    """What a lookup does when the wheel does not carry the family."""

    def test_the_users_own_font_directory_is_the_second_stop(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        family = tmp_path / ".immich-memories" / "fonts" / "Inter"
        family.mkdir(parents=True)
        (family / "Inter-Medium.ttf").write_bytes(b"\x00\x01\x00\x00")
        from immich_memories.titles.fonts import get_system_font

        assert get_system_font("Inter") == str(family / "Inter-Medium.ttf")

    def test_nothing_anywhere_still_returns_a_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setattr("immich_memories.titles.fonts._SYSTEM_FONTS", [])
        from immich_memories.titles.fonts import get_system_font

        assert get_system_font("Nonesuch") == "Arial"

    def test_the_sdf_renderer_takes_the_bundled_family_first(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        from immich_memories.titles.sdf_font import find_font

        found = find_font("Montserrat", "bold")

        assert found is not None
        assert found.parent.parent.name == "bundled_fonts"
