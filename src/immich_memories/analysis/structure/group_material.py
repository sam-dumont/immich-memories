"""What a group of pictures can be made of: photos of the finished film, and extra ones around them.

It is an offer and changes nothing. A group takes some of `photos` out of the film's shots and
shows them together with some of `extras`; everything else, and the film itself, stays as it is.
Take what there is of a moment (`moment`) or a period (`taken`), count it, and size the group to
that: what is not here doesn't exist, and nothing at all is a fine answer. A picture that comes
from somewhere else, such as an event's official photos, goes through the same checks: its maker
names it when it is asked (`UnitMaker.extra_pictures`), and `why_not` has the answer.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from typing import Any, Literal

from immich_memories.analysis.film.material import STILL_KINDS
from immich_memories.api.models import Asset

__all__ = ["ExtraPicture", "FilmPhoto", "GroupMaterial", "SCENERY"]

Shape = Literal["portrait", "landscape", "square", "unknown"]

# `who` of a picture with nobody on it in a film about a person: one of them is enough for a group.
SCENERY = "scenery"


@dataclass(frozen=True, slots=True)
class FilmPhoto:
    """A photo of the film that may move into a group. A starred one is better left alone."""

    asset_id: str
    taken: datetime
    # The capture moment, "" when it has none.
    moment: str
    # Its place among the film's shots, from 0, and the seconds it plays there.
    position: int
    seconds: float
    starred: bool
    shape: Shape


@dataclass(frozen=True, slots=True)
class ExtraPicture:
    """A picture the film left out that passed every check to be shown beside its shots."""

    asset_id: str
    taken: datetime
    moment: str
    # How many of the film's shots come before it, and the one it goes with.
    after: int
    beside: str
    # More of that shot's own moment, or of the time around it.
    purpose: Literal["moment", "period"]
    # In a film about a person: them, someone close, company or scenery. Empty in any other.
    who: str
    starred: bool
    quality: float
    shape: Shape


@dataclass(frozen=True, slots=True)
class GroupMaterial:
    """The pictures on offer: `photos` with the unstarred first, `extras` with the best first.

    `ties` says what each picture has in common with others (`structure.picture_ties`): a group is
    about one of them, or its pictures are a loose mix.

    `refused` and `not_looked_at` account for the rest of the pictures the film left out, by the
    reasons of `structure.extra_picture_rules`.
    """

    photos: tuple[FilmPhoto, ...] = ()
    extras: tuple[ExtraPicture, ...] = ()
    refused: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    not_looked_at: tuple[str, ...] = ()
    ties: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def tied_to(
        self, asset_ids: Collection[str], extras: Iterable[ExtraPicture]
    ) -> list[tuple[ExtraPicture, ...]]:
        """These extra pictures by what they have in common with all of these shots: one choice for
        each thing the shots share, never a mix of two."""
        shared = [dict.fromkeys(self.ties.get(key, ())) for key in asset_ids]
        common = [tie for tie in shared[0] if all(tie in ties for ties in shared)] if shared else []
        there = tuple(extras)
        choices = (
            tuple(e for e in there if tie in self.ties.get(e.asset_id, ())) for tie in common
        )
        return [choice for choice in dict.fromkeys(choices) if choice]

    def why_not(self, asset_id: str) -> str | None:
        """Why a picture may not be shown as an extra one, whoever proposes it; None when it may.

        The one answer every group, run and map goes by. The reasons are the names in
        `extra_picture_rules.REFUSALS`; a picture this film knows nothing about is refused.
        """
        if any(extra.asset_id == asset_id for extra in self.extras):
            return None
        if asset_id in self.not_looked_at:
            return "not looked at"
        return next((why for why, ids in self.refused.items() if asset_id in ids), "unknown")

    def without(self, asset_ids: Collection[str]) -> GroupMaterial:
        """What is left once other units took these pictures."""
        return replace(
            self,
            photos=tuple(photo for photo in self.photos if photo.asset_id not in asset_ids),
            extras=tuple(extra for extra in self.extras if extra.asset_id not in asset_ids),
        )

    def as_record(self) -> dict[str, Any]:
        """The same as JSON values, for the plan the run keeps."""
        return {
            "photos": [_row(photo) for photo in self.photos],
            "extras": [_row(extra) for extra in self.extras],
            "refused": {reason: list(ids) for reason, ids in self.refused.items()},
            "not_looked_at": list(self.not_looked_at),
            "ties": {asset_id: list(ties) for asset_id, ties in self.ties.items()},
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> GroupMaterial:
        return cls(
            tuple(FilmPhoto(**_dated(row)) for row in record.get("photos", ())),
            tuple(ExtraPicture(**_dated(row)) for row in record.get("extras", ())),
            {reason: tuple(ids) for reason, ids in record.get("refused", {}).items()},
            tuple(record.get("not_looked_at", ())),
            ties={asset_id: tuple(ties) for asset_id, ties in record.get("ties", {}).items()},
        )


def _row(picture: FilmPhoto | ExtraPicture) -> dict[str, Any]:
    return asdict(picture) | {"taken": picture.taken.isoformat()}


def _dated(row: Mapping[str, Any]) -> dict[str, Any]:
    return {**row, "taken": datetime.fromisoformat(row["taken"])}


def shape_of(asset: Asset) -> Shape:
    if asset.width <= 0 or asset.height <= 0:
        return "unknown"
    if asset.width == asset.height:
        return "square"
    return "portrait" if asset.height > asset.width else "landscape"


def movable_photos(
    cut: Sequence[Mapping[str, Any]], assets: Mapping[str, Asset], moment_of: Mapping[str, str]
) -> tuple[FilmPhoto, ...]:
    """The film's photos that may move into a group, those the owner didn't star first.

    Never one that plays (a video, a Live Photo in motion) or already shares its screen.
    """
    photos = [
        FilmPhoto(
            asset.id,
            asset.local_taken_at,
            moment_of.get(asset.id, ""),
            position,
            float(row["seconds"]),
            asset.is_favorite,
            shape_of(asset),
        )
        for position, row in enumerate(cut)
        if row.get("kind") in STILL_KINDS
        # Every shot names its screen; one of its own holds that shot alone.
        and len(row.get("slot") or ()) <= 1
        and (asset := assets[row["asset_id"]])
    ]
    return tuple(sorted(photos, key=lambda photo: (photo.starred, photo.position)))
