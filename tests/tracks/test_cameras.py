"""Whose camera is whose, from the days each was used on and nothing else."""

from datetime import UTC, date, datetime, timedelta

from immich_memories.api.models import Asset, ExifInfo
from immich_memories.tracks.cameras import HouseholdCameras
from tests.conftest import make_asset

FILM = date(2024, 6, 1)
OLD, NEW, GUEST = "Old phone", "New phone", "Guest camera"


def _on(camera: str, *days: int) -> list[Asset]:
    """A picture by this camera on each of these days, counted from the film's."""
    noon = datetime(FILM.year, FILM.month, FILM.day, 12, tzinfo=UTC)
    return [
        make_asset(f"{camera[:3]}-{n}", file_created_at=noon + timedelta(days=n)).model_copy(
            update={"exif_info": ExifInfo(model=camera)}
        )
        for n in days
    ]


def _foreign(camera: str, film: list[Asset], library: list[Asset]) -> bool:
    return HouseholdCameras(film, lambda: library).is_foreign(camera, FILM)


def test_a_phone_bought_yesterday_belongs_to_a_household_of_many_years():
    library = _on(OLD, *range(-900, -1)) + _on(NEW, -1, 1)

    assert not _foreign(NEW, _on(NEW, 0), library)


def test_a_phone_first_used_on_the_films_day_has_replaced_the_old_one():
    assert not _foreign(NEW, _on(NEW, 0), _on(OLD, *range(-900, 0)))


def test_a_camera_beside_a_familiar_one_that_day_is_a_guests():
    assert _foreign(GUEST, _on(GUEST, 0) + _on(OLD, 0), _on(OLD, *range(-900, 0)))


def test_a_camera_that_never_came_back_is_a_guests():
    assert _foreign(GUEST, _on(GUEST, 0), _on(OLD, *range(-30, 0), 1, 2, 3))


def test_a_librarys_very_first_day_has_no_strangers():
    film = _on(OLD, 0) + _on(NEW, 0)

    assert not _foreign(OLD, film, [])
    assert not _foreign(NEW, film, [])
