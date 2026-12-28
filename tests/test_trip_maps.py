"""Tests for trip map rendering and trip title generation."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import MagicMock


class TestGenerateTripTitle:
    """Trip title text generation for map overview frames."""

    def test_two_weeks_single_month(self):
        """14-day trip within July → month name, not season."""
        from immich_memories.titles._trip_titles import generate_trip_title

        result = generate_trip_title(
            location_name="Île d'Oléron, France",
            start_date=date(2025, 7, 5),
            end_date=date(2025, 7, 18),
        )
        assert result == "TWO WEEKS IN ÎLE D'OLÉRON, FRANCE, JULY 2025"

    def test_two_weeks_cross_month_uses_season(self):
        """14-day trip spanning Jul-Aug → season name."""
        from immich_memories.titles._trip_titles import generate_trip_title

        result = generate_trip_title(
            location_name="Île d'Oléron, France",
            start_date=date(2025, 7, 20),
            end_date=date(2025, 8, 2),
        )
        assert result == "TWO WEEKS IN ÎLE D'OLÉRON, FRANCE, SUMMER 2025"

    def test_weekend_trip(self):
        """2-day trip in a single month → month name, not season."""
        from immich_memories.titles._trip_titles import generate_trip_title

        result = generate_trip_title(
            location_name="Barcelona, Spain",
            start_date=date(2025, 3, 8),
            end_date=date(2025, 3, 9),
        )
        assert result == "A WEEKEND IN BARCELONA, SPAIN, MARCH 2025"

    def test_ten_days_winter(self):
        """10-day trip in December → '10 DAYS IN ..., DECEMBER 2024'."""
        from immich_memories.titles._trip_titles import generate_trip_title

        result = generate_trip_title(
            location_name="Lanzarote, Spain",
            start_date=date(2024, 12, 20),
            end_date=date(2024, 12, 29),
        )
        assert result == "10 DAYS IN LANZAROTE, SPAIN, DECEMBER 2024"

    def test_one_week(self):
        """7-day trip → 'A WEEK IN ...'."""
        from immich_memories.titles._trip_titles import generate_trip_title

        result = generate_trip_title(
            location_name="London, UK",
            start_date=date(2025, 10, 1),
            end_date=date(2025, 10, 7),
        )
        assert result == "A WEEK IN LONDON, UK, OCTOBER 2025"


class TestMapTitleRatioConsistency:
    """Font size should be consistent across orientations."""

    def test_portrait_and_landscape_target_same_font_size(self):
        """The map_title_ratio formula produces same absolute px in both orientations."""
        # Landscape 1920x1080
        landscape_ratio = 0.135 * min(1920, 1080) / 1080
        landscape_px = int(1080 * landscape_ratio)

        # Portrait 1080x1920
        portrait_ratio = 0.135 * min(1080, 1920) / 1920
        portrait_px = int(1920 * portrait_ratio)

        assert landscape_px == portrait_px


class TestLocationDividerInsertion:
    """Location-based clip dividers for trip memories."""

    def test_inserts_divider_on_location_change(self):
        """Clips with locations >30km apart get a divider between them."""

        from immich_memories.processing.title_divider_planner import TitleDividerPlanner

        clips = [
            self._make_clip("clip1.mp4", lat=41.39, lon=2.17, name="Barcelona"),
            self._make_clip("clip2.mp4", lat=41.39, lon=2.17, name="Barcelona"),
            # Paris is >800km from Barcelona → should trigger divider
            self._make_clip("clip3.mp4", lat=48.86, lon=2.35, name="Paris"),
        ]

        mock_gen = MagicMock()
        mock_gen.generate_location_card_screen.return_value = MagicMock(
            path=Path("/tmp/location_Paris.mp4")
        )
        mock_settings = MagicMock(home_radius_km=None)
        mock_settings.month_divider_duration = 2.0

        planner = TitleDividerPlanner(mock_gen, mock_settings)
        result = planner.build_clips_with_location_dividers(clips, None)

        # 3 content clips + 1 location divider = 4
        assert len(result) == 4
        assert result[2].is_title_screen  # divider before Paris
        assert result[2].asset_id == "location_Paris"

    def test_no_divider_for_same_location(self):
        """Clips at the same location should not get dividers."""
        from immich_memories.processing.title_divider_planner import TitleDividerPlanner

        clips = [
            self._make_clip("clip1.mp4", lat=41.39, lon=2.17, name="Barcelona"),
            self._make_clip("clip2.mp4", lat=41.40, lon=2.18, name="Barcelona"),
        ]

        planner = TitleDividerPlanner(MagicMock(), MagicMock(home_radius_km=None))
        result = planner.build_clips_with_location_dividers(clips, None)

        assert len(result) == 2  # No dividers

    def test_timeline_plan_caps_location_dividers(self):
        """Eligible location changes cannot exceed the title planner's cap."""

        from immich_memories.processing.title_divider_planner import TitleDividerPlanner

        clips = [
            self._make_clip("brussels.mp4", lat=50.85, lon=4.35, name="Brussels"),
            self._make_clip("paris.mp4", lat=48.86, lon=2.35, name="Paris"),
            self._make_clip("lyon.mp4", lat=45.76, lon=4.84, name="Lyon"),
        ]
        generator = MagicMock()
        generator.generate_location_card_screen.return_value = MagicMock(
            path=Path("/tmp/location.mp4")
        )
        title_settings = MagicMock(home_radius_km=None)
        title_settings.month_divider_duration = 2.0
        title_settings.max_dividers = 1

        planner = TitleDividerPlanner(generator, title_settings)
        result = planner.build_clips_with_location_dividers(clips, None)

        assert len([clip for clip in result if clip.is_title_screen]) == 1
        generator.generate_location_card_screen.assert_called_once()

    def test_clips_without_gps_pass_through(self):
        """Clips without GPS should pass through without dividers."""

        from immich_memories.processing.title_divider_planner import TitleDividerPlanner

        clips = [
            self._make_clip("clip1.mp4", lat=41.39, lon=2.17, name="Barcelona"),
            self._make_clip("clip2.mp4"),  # No GPS
            self._make_clip("clip3.mp4", lat=48.86, lon=2.35, name="Paris"),
        ]

        mock_gen = MagicMock()
        mock_gen.generate_location_card_screen.return_value = MagicMock(
            path=Path("/tmp/location_Paris.mp4")
        )
        mock_settings = MagicMock(home_radius_km=None)
        mock_settings.month_divider_duration = 2.0

        planner = TitleDividerPlanner(mock_gen, mock_settings)
        result = planner.build_clips_with_location_dividers(clips, None)

        # clip1, clip2 (no GPS), divider, clip3 = 4
        assert len(result) == 4

    @staticmethod
    def _make_clip(
        path: str = "test.mp4",
        lat: float | None = None,
        lon: float | None = None,
        name: str | None = None,
    ):
        from pathlib import Path as P

        from immich_memories.processing.assembly_config import AssemblyClip

        return AssemblyClip(
            path=P(path),
            duration=5.0,
            latitude=lat,
            longitude=lon,
            location_name=name,
        )
