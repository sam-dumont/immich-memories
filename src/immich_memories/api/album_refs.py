"""Albums as the app refers to them, and whether one was made for a given film."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


class AlbumNotFoundError(LookupError):
    """Raised when an album reference matches no album name or ID."""


class AmbiguousAlbumError(LookupError):
    """Raised when an album name matches more than one album.

    Immich libraries synced from iOS routinely carry several albums with the
    same name ('Récentes', 'Favorites'), so a name alone is not an identifier.
    """


@dataclass(frozen=True)
class AlbumRef:
    """An album resolved to its ID, display name and asset count.

    ``start`` and ``end`` are when its earliest and latest pictures were taken,
    as Immich reports them; None when Immich did not say. ``updated_at`` is Immich's
    own stamp for the album, which moves when its members do.
    """

    id: str
    name: str
    asset_count: int
    start: datetime | None = None
    end: datetime | None = None
    updated_at: str | None = None


# WHY these two bars are relative, never a fixed size or a list of names: a
# phone's catch-all ("Recents", in whatever language the phone speaks) is 600
# pictures in one library and 38,000 in another, and a trip album in a small
# library can be bigger than a whole year in another. What sets a catch-all
# apart is its proportion to the film. At most `pool` of an album's pictures
# can belong to the film, so an album more than twice the pool's size is
# mostly other films. And an album whose dates run mostly outside the window
# is filed around some other time.
_MAX_ALBUM_TO_POOL = 2.0
_MIN_SPAN_INSIDE_WINDOW = 0.75


@dataclass(frozen=True)
class FilmScope:
    """The window a film covers and how many pictures it drew from.

    ``pool`` is every picture the film could have picked (the period's, or the
    person's within it), not the cut.
    """

    start: datetime
    end: datetime
    pool: int

    def is_curated_for(self, album: AlbumRef) -> bool:
        """Whether this album was made for a film like this one.

        A catch-all holding most of the cut is not the film's name: it holds most
        of every cut. An album counts only when it is not out of proportion to
        the film's pool and its own dates fall mostly inside the film's window.
        A person film over twenty years holds a decade-long catch-all's whole
        span, so there size alone decides.
        """
        if album.asset_count > _MAX_ALBUM_TO_POOL * max(self.pool, 1):
            return False
        if album.start is None or album.end is None:
            return True
        album_start, album_end = _utc(album.start), _utc(album.end)
        span = (album_end - album_start).total_seconds()
        inside = (
            min(album_end, _utc(self.end)) - max(album_start, _utc(self.start))
        ).total_seconds()
        if span <= 0:
            return inside >= 0
        return inside / span >= _MIN_SPAN_INSIDE_WINDOW


def _utc(moment: datetime) -> datetime:
    # A naive window is the run's own local days; a day either way is noise at
    # the proportions these bars judge.
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


def _album_date(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def album_ref(album: dict) -> AlbumRef:
    return AlbumRef(
        id=album["id"],
        name=album.get("albumName") or album["id"],
        asset_count=album.get("assetCount") or 0,
        start=_album_date(album.get("startDate")),
        end=_album_date(album.get("endDate")),
        updated_at=album.get("updatedAt") or None,
    )
