"""The date an uploaded film is filed under: what it is about, or when it was made (#3179)."""

from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from immich_memories.api.models import Asset, AssetType
from immich_memories.delivery_timestamp import film_date
from immich_memories.memory_types.date_builders import build_on_this_day
from immich_memories.memory_types.registry import MemoryType

PARIS_SUMMER = timezone(timedelta(hours=2))
PARIS_WINTER = timezone(timedelta(hours=1))
NEW_YORK_WINTER = timezone(timedelta(hours=-5))
MADE = datetime(2026, 12, 20, 9, 15, tzinfo=PARIS_WINTER)


def _picture(local: datetime) -> Asset:
    """An asset shot at the given local wall clock, the way Immich reports one."""
    instant = local.astimezone(UTC)
    return Asset(
        id="picture-" + local.isoformat().replace(":", "-").replace("+", ""),
        type=AssetType.IMAGE,
        fileCreatedAt=instant,
        fileModifiedAt=instant,
        updatedAt=instant,
        localDateTime=local.replace(tzinfo=UTC),
    )


def _logical(memory_type, start, end, pictures=()):
    return film_date(
        mode="logical",
        memory_type=memory_type,
        date_start=start,
        date_end=end,
        assets=pictures,
        now=MADE,
    )


def _end_of(day: date, zone: timezone) -> datetime:
    return datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=zone)


@pytest.fixture
def paris_clock(monkeypatch):
    """The machine's own zone, for a film whose pictures say nothing about theirs."""
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


class TestLogicalDate:
    def test_on_this_day_is_that_day_this_year_not_its_newest_clip(self):
        """Made a day later for 20 December, its newest clip from 21 December last year."""
        ranges = build_on_this_day(date(2026, 12, 20), years_back=5)
        newest_clip = _picture(datetime(2025, 12, 21, 17, 28, tzinfo=PARIS_WINTER))

        filed = film_date(
            mode="logical",
            memory_type=MemoryType.ON_THIS_DAY,
            date_start=ranges[-1].start,
            date_end=ranges[0].end,
            assets=[newest_clip],
            now=MADE + timedelta(days=1),
        )

        assert filed == _end_of(date(2026, 12, 20), PARIS_WINTER)

    def test_on_this_day_made_for_another_day_takes_that_day(self):
        """`--day` picks the anniversary: the film is about that day, this year."""
        ranges = build_on_this_day(date(2026, 3, 4), years_back=3)

        filed = _logical(MemoryType.ON_THIS_DAY, ranges[-1].start, ranges[0].end)

        assert filed.date() == date(2026, 3, 4)

    @pytest.mark.parametrize(
        ("anniversary"),
        [date(2026, 1, 1), date(2025, 12, 31)],
        ids=["new-year", "new-year-eve"],
    )
    def test_on_this_day_at_the_turn_of_the_year(self, anniversary):
        """The window around 1 January (or 31 December) crosses a year; the day does not move."""
        ranges = build_on_this_day(anniversary, years_back=2)

        filed = _logical(MemoryType.ON_THIS_DAY, ranges[-1].start, ranges[0].end)

        assert filed.date() == anniversary

    @pytest.mark.parametrize(
        ("memory_type", "start", "end"),
        [
            (MemoryType.YEAR_IN_REVIEW, date(2025, 1, 1), date(2025, 12, 31)),
            (MemoryType.SEASON, date(2025, 6, 21), date(2025, 9, 22)),
            (MemoryType.MONTHLY_HIGHLIGHTS, date(2025, 11, 1), date(2025, 11, 30)),
            (None, date(2025, 2, 3), date(2025, 4, 5)),  # a custom period
            (MemoryType.TRIP, date(2025, 8, 2), date(2025, 8, 16)),
            (MemoryType.PERSON_SPOTLIGHT, date(2020, 5, 1), date(2025, 10, 9)),
            (MemoryType.MULTI_PERSON, date(2024, 1, 1), date(2024, 12, 31)),
            (MemoryType.ALBUM, date(2025, 7, 1), date(2025, 7, 14)),
            (MemoryType.HOLIDAY, date(2025, 12, 24), date(2025, 12, 26)),
            (MemoryType.SPECIAL_DAY, date(2025, 9, 13), date(2025, 9, 13)),
        ],
        ids=lambda value: str(value) if not isinstance(value, date) else value.isoformat(),
    )
    def test_a_period_or_window_is_filed_at_its_end(self, memory_type, start, end):
        """Its last moment, wherever its newest picture happens to fall."""
        early = _picture(datetime(start.year, start.month, start.day, 10, 0, tzinfo=PARIS_WINTER))

        filed = _logical(memory_type, start, end, [early])

        assert filed == _end_of(end, PARIS_WINTER)

    def test_a_window_given_as_datetimes_ends_on_its_last_day(self):
        """The CLI hands the window over as DateRange datetimes, the saved-cut path as dates."""
        filed = _logical(
            MemoryType.MONTHLY_HIGHLIGHTS,
            datetime(2025, 11, 1, 0, 0),
            datetime(2025, 11, 30, 23, 59, 59),
            [_picture(datetime(2025, 11, 3, 12, 0, tzinfo=PARIS_WINTER))],
        )

        assert filed == _end_of(date(2025, 11, 30), PARIS_WINTER)

    def test_a_free_text_film_ends_where_its_resolved_window_does(self):
        """`--ask` resolves to a window and a type like any other film; the end of it files it."""
        filed = _logical(MemoryType.PERSON_SPOTLIGHT, date(2023, 4, 1), date(2023, 4, 30))

        assert filed.date() == date(2023, 4, 30)

    def test_a_film_with_no_window_is_dated_when_it_was_made(self):
        """Never a clip's date: with nothing to say what it is about, the creation time."""
        clip = _picture(datetime(2025, 12, 21, 17, 28, tzinfo=PARIS_WINTER))

        assert _logical(None, None, None, [clip]) == MADE


class TestNeverAfterItWasMade:
    """No film is about the future: the date stops at the moment the film is made (#3185)."""

    def test_this_year_s_film_made_in_december_is_dated_when_it_was_made(self):
        """`--year 2026` on 20 December: 31 December has not happened yet."""
        filed = _logical(
            MemoryType.YEAR_IN_REVIEW,
            date(2026, 1, 1),
            date(2026, 12, 31),
            [_picture(datetime(2026, 12, 19, 15, 0, tzinfo=PARIS_WINTER))],
        )

        assert filed == MADE

    def test_the_moment_it_was_made_is_told_in_the_pictures_zone(self):
        """The same time-zone rule as the logical date: the zone most pictures share."""
        filed = _logical(
            MemoryType.YEAR_IN_REVIEW,
            date(2026, 1, 1),
            date(2026, 12, 31),
            [_picture(datetime(2026, 12, 18, 9, 0, tzinfo=NEW_YORK_WINTER))],
        )

        assert filed == MADE
        assert filed.utcoffset() == NEW_YORK_WINTER.utcoffset(None)

    def test_an_end_in_the_future_is_dated_when_it_was_made(self):
        """`--start 2026-12-01 --end 2027-03-31`: the film covers what has happened so far."""
        assert _logical(None, date(2026, 12, 1), date(2027, 3, 31)) == MADE

    def test_on_this_day_made_on_the_day_is_dated_when_it_was_made(self):
        """Today's On This Day is about today, and today is not over yet."""
        ranges = build_on_this_day(date(2026, 12, 20), years_back=5)

        filed = _logical(MemoryType.ON_THIS_DAY, ranges[-1].start, ranges[0].end)

        assert filed == MADE

    def test_a_period_that_ended_keeps_its_last_moment(self):
        """Last month, made this morning: the cap changes nothing."""
        filed = _logical(MemoryType.MONTHLY_HIGHLIGHTS, date(2026, 11, 1), date(2026, 11, 30))

        assert filed.replace(tzinfo=None) == datetime(2026, 11, 30, 23, 59, 59)


class TestZone:
    def test_the_zone_most_pictures_share_tells_the_time(self):
        """A trip abroad lands in the timeline where its own pictures sit."""
        pictures = [
            _picture(datetime(2025, 2, 10, 9, 0, tzinfo=NEW_YORK_WINTER)),
            _picture(datetime(2025, 2, 11, 9, 0, tzinfo=NEW_YORK_WINTER)),
            _picture(datetime(2025, 2, 12, 20, 0, tzinfo=PARIS_WINTER)),
        ]

        filed = _logical(MemoryType.TRIP, date(2025, 2, 10), date(2025, 2, 12), pictures)

        assert filed == _end_of(date(2025, 2, 12), NEW_YORK_WINTER)

    @pytest.mark.usefixtures("paris_clock")
    @pytest.mark.parametrize(
        ("end", "offset"),
        [(date(2025, 7, 31), timedelta(hours=2)), (date(2025, 1, 31), timedelta(hours=1))],
        ids=["summer-time", "winter-time"],
    )
    def test_without_a_zone_on_any_picture_the_machine_s_zone_on_that_day(self, end, offset):
        filed = _logical(MemoryType.MONTHLY_HIGHLIGHTS, end.replace(day=1), end)

        assert filed.replace(tzinfo=None) == datetime(end.year, end.month, end.day, 23, 59, 59)
        assert filed.utcoffset() == offset


class TestCreatedDate:
    def test_the_created_option_dates_the_film_when_it_was_made(self):
        ranges = build_on_this_day(date(2026, 12, 20), years_back=5)

        filed = film_date(
            mode="created",
            memory_type=MemoryType.ON_THIS_DAY,
            date_start=ranges[-1].start,
            date_end=ranges[0].end,
            assets=[_picture(datetime(2025, 12, 21, 17, 28, tzinfo=PARIS_WINTER))],
            now=MADE,
        )

        assert filed == MADE

    @pytest.mark.usefixtures("paris_clock")
    def test_the_creation_time_carries_the_machine_s_zone(self):
        filed = film_date(
            mode="created",
            memory_type=MemoryType.YEAR_IN_REVIEW,
            date_start=date(2025, 1, 1),
            date_end=date(2025, 12, 31),
            assets=[],
        )

        assert filed.utcoffset() in {timedelta(hours=1), timedelta(hours=2)}
        assert abs(filed - datetime.now(UTC)) < timedelta(minutes=1)


class TestTheFilmCarriesItsDate:
    def _params(self, tmp_path, *, mode: str):
        from unittest.mock import MagicMock

        from immich_memories.api.models import VideoClipInfo
        from immich_memories.config import Config
        from immich_memories.generate import GenerationParams

        config = Config()
        config.upload.film_date = mode
        # WHY: uploading is a write against a live Immich server.
        client = MagicMock()
        client.upload_memory.return_value = {"asset_id": "asset-1"}
        return GenerationParams(
            clips=[
                VideoClipInfo(asset=_picture(datetime(2025, 11, 3, 12, 0, tzinfo=PARIS_WINTER)))
            ],
            output_path=tmp_path / "memory.mp4",
            config=config,
            client=client,
            upload_enabled=True,
            memory_type=MemoryType.MONTHLY_HIGHLIGHTS,
            date_start=date(2025, 11, 1),
            date_end=date(2025, 11, 30),
        )

    def test_the_upload_files_the_film_at_the_end_of_its_month(self, tmp_path):
        from unittest.mock import MagicMock

        from immich_memories.generate_delivery import deliver_completed_artifact

        params = self._params(tmp_path, mode="logical")
        film = params.output_path
        film.write_bytes(b"film")

        deliver_completed_artifact(params, film, MagicMock())

        assert params.client.upload_memory.call_args.kwargs["captured_at"] == _end_of(
            date(2025, 11, 30), PARIS_WINTER
        )

    def test_the_upload_with_the_created_option_files_it_when_it_was_made(self, tmp_path):
        from unittest.mock import MagicMock

        from immich_memories.generate_delivery import deliver_completed_artifact

        params = self._params(tmp_path, mode="created")
        film = params.output_path
        film.write_bytes(b"film")

        deliver_completed_artifact(params, film, MagicMock())

        sent = params.client.upload_memory.call_args.kwargs["captured_at"]
        assert abs(sent - datetime.now(UTC)) < timedelta(minutes=1)

    def test_the_rendered_film_is_stamped_with_the_same_date(self, tmp_path):
        """Immich reads the container's own capture tags after the upload; they must agree."""
        from immich_memories.generate_settings import film_date_of

        assert film_date_of(self._params(tmp_path, mode="logical")) == _end_of(
            date(2025, 11, 30), PARIS_WINTER
        )


def test_the_config_key_defaults_to_the_logical_date_and_refuses_other_values():
    from pydantic import ValidationError

    from immich_memories.config.models.automation import UploadConfig

    assert UploadConfig().film_date == "logical"
    assert UploadConfig(film_date="created").film_date == "created"
    with pytest.raises(ValidationError):
        UploadConfig(film_date="newest_clip")
