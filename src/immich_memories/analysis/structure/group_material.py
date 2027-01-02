"""What a group of pictures can be made of: photos of the finished film, and extra ones around them.

It is an offer and changes nothing. A group takes some of `photos` out of the film's shots and
shows them together with some of `extras`; everything else, and the film itself, stays as it is.
Take what there is of a moment (`moment`) or a period (`taken`), count it, and size the group to
that: what is not here doesn't exist, and nothing at all is a fine answer. A picture that comes
from somewhere else, such as an event's official photos, goes through the same checks: its maker
names it when it is asked (`UnitMaker.extra_pictures`), and `why_not` has the answer.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from itertools import chain
from typing import Any, Literal

from immich_memories.analysis.film.material import STILL_KINDS
from immich_memories.analysis.film.straight_cuts import shot_facts
from immich_memories.api.models import Asset
from immich_memories.processing.face_run import Face
from immich_memories.processing.group_scene import ScenePicture

__all__ = [
    "THEMES",
    "ExtraPicture",
    "ExtraVideo",
    "FilmPhoto",
    "FacesInTime",
    "GroupMaterial",
    "GroupScreen",
    "PersonRun",
    "SCENERY",
    "STRANGERS",
    "Theme",
]

Box = tuple[float, float, float, float]
Shape = Literal["portrait", "landscape", "square", "unknown"]

# `who` of a picture with nobody on it in a film about a person: one of them is enough for a group.
SCENERY = "scenery"
# The subjects a film keeps coming back to, among what it looks for.
THEMES = "themes"
# In a film of one event with somebody who comes back in its photos: only people it doesn't know.
STRANGERS = "strangers"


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
    # Nobody is on it, so another picture may lie over it.
    empty: bool = False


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
    # In a film about a person: them, someone close, company or scenery. In any other:
    # strangers, or nothing.
    who: str
    starred: bool
    quality: float
    shape: Shape
    # The share of it that is black.
    dark: float = 0.0
    # What kind of picture it is, in the words of the film's `kinds`.
    kind: str = ""
    place: tuple[float, float] | None = None


@dataclass(frozen=True, slots=True)
class ExtraVideo:
    """A piece outside speech, in source seconds. A sound or a movement peaks at `peak`."""

    asset_id: str
    taken: datetime
    begins: float
    ends: float
    peak: float
    sound: bool
    after: int
    beside: str
    starred: bool


@dataclass(frozen=True, slots=True)
class PersonRun:
    """One person in one pose on several days, in the order they were taken, and where they are on
    each picture: left, top, right and bottom in shares of it."""

    pictures: tuple[ExtraPicture, ...]
    boxes: tuple[tuple[float, float, float, float], ...]


@dataclass(frozen=True, slots=True)
class FacesInTime:
    """The film's person from one day to another: the photos the film left out, by date, and the
    photo of the film they end on (`last`). `places` says where the eyes are on each."""

    pictures: tuple[ExtraPicture, ...]
    last: str
    places: Mapping[str, Face]


@dataclass(frozen=True, slots=True)
class Theme:
    """One subject: the shots of the film that show it, by date, and the extra pictures that may
    stand with them, the best first and each unlike the ones before it. `or_else` is the same
    subject with other shots, for a film that has no room for it here, and `strength` how much
    of a subject it is, against the strongest one of the period."""

    shots: tuple[str, ...]
    extras: tuple[str, ...]
    or_else: Theme | None = None
    strength: float = 1.0

    @property
    def places(self) -> tuple[Theme, ...]:
        return (self,) if self.or_else is None else (self, *self.or_else.places)

    @classmethod
    def from_record(cls, row: Mapping[str, Any]) -> Theme:
        other = row.get("or_else")
        return cls(
            tuple(row["shots"]),
            tuple(row["extras"]),
            other and cls.from_record(other),
            row.get("strength", 1.0),
        )


Likeness = Callable[[str, str], float | None]


def nobody_can_tell(_one: str, _other: str) -> None:
    """The likeness of two pictures in a film that has no scene prints."""


@dataclass(frozen=True, slots=True)
class GroupScreen:
    """The screen the film's groups are drawn on, and what placing one of its pictures needs, once
    it is decoded into a box of this size."""

    canvas: tuple[int, int]
    picture: Callable[[str, tuple[int, int]], ScenePicture]


@dataclass(frozen=True, slots=True)
class GroupMaterial:
    """The pictures on offer: `photos` with the unstarred first, `extras` with the best first.

    `ties` says what each picture has in common with others (`structure.picture_ties`): a group is
    about one of them, or its pictures are a loose mix.

    `person_runs` are the runs of the film's person it may choose one from, the best first. Their
    pictures may be among `extras` too: whichever unit takes one, the other goes without.

    `refused` and `not_looked_at` account for the rest of the pictures the film left out, by the
    reasons of `structure.extra_picture_rules`.
    """

    photos: tuple[FilmPhoto, ...] = ()
    extras: tuple[ExtraPicture, ...] = ()
    refused: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    not_looked_at: tuple[str, ...] = ()
    # The film is about one event (`planning.one_event`): its groups then draw from all of it.
    one_event: bool = False
    ties: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # The film's person in one place on other days, the best run first.
    person_runs: tuple[PersonRun, ...] = ()
    # The face of the person a film is about, through all of its time. With it, there are no
    # `person_runs`: one run through time is enough for a film.
    faces: FacesInTime | None = None
    # Where the face of the person most of the film is about is on each picture that shows it
    # clearly and nobody else, in shares of it. With `faces` there are none: a film shows somebody
    # through time once.
    heads: Mapping[str, Box] = field(default_factory=dict)
    # What a passage of the film can be about (`structure.themes`), the strongest first.
    themes: tuple[Theme, ...] = ()
    # Pictures only their own theme may show, as they look like something of another day, and what
    # each looks like among the pictures on offer: once one of two is shown, the other isn't.
    of_themes: tuple[ExtraPicture, ...] = ()
    alike: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # How many of the film's shots are of each kind, for groups that show what the film shows.
    kinds: Mapping[str, int] = field(default_factory=dict)
    # How much two pictures look alike, None where nobody can tell. Only for choosing: the record
    # doesn't keep it.
    likeness: Likeness = field(default=nobody_can_tell, compare=False, repr=False)
    # Where a group is shown, to find out if every picture has a place there; None when nobody can
    # tell.
    screen: GroupScreen | None = field(default=None, compare=False, repr=False)
    # Other frames in capture order, by the photo the film chose.
    bursts: dict[str, tuple[ExtraPicture, ...]] = field(default_factory=dict)
    videos: tuple[ExtraVideo, ...] = ()
    # Known people on each geotagged picture, by id. Two empty sets match too.
    people: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # Close shots in capture order. A picture too weak to stand alone can still play here.
    things: tuple[ExtraPicture, ...] = ()

    def with_people_at_places(self, pictures: Iterable[Asset]) -> GroupMaterial:
        """Keep the same set of people together whichever order Immich reported them in."""
        people = {
            asset.id: tuple(sorted({person.id for person in asset.people}))
            for asset in pictures
            if asset.people and shot_facts(asset).place is not None
        }
        return replace(self, people=people)

    @property
    def for_themes(self) -> tuple[ExtraPicture, ...]:
        """Every picture a theme may show."""
        return (*self.extras, *self.of_themes)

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

    def of_one_person_run(self, asset_ids: Collection[str]) -> bool:
        """Whether these pictures are of one and the same run of the film's person."""
        return any(
            asset_ids and set(asset_ids) <= {row.asset_id for row in run.pictures}
            for run in self.person_runs
        )

    def of_the_faces(self, asset_ids: Collection[str]) -> bool:
        """Whether these pictures are of the run of the person's faces."""
        run = self.faces
        return run is not None and set(asset_ids) <= {row.asset_id for row in run.pictures}

    def picture(self, asset_id: str) -> ExtraPicture | None:
        """The picture with this id that a group, a theme or a run of the film may show."""
        runs = [run.pictures for run in self.person_runs]
        faces = self.faces.pictures if self.faces else ()
        every = chain(self.for_themes, *runs, faces, self.things, *self.bursts.values())
        return next((extra for extra in every if extra.asset_id == asset_id), None)

    def why_not(self, asset_id: str) -> str | None:
        """Why a picture may not be shown as an extra one, whoever proposes it; None when it may.

        The one answer every group, run and map goes by. The reasons are the names in
        `extra_picture_rules.REFUSALS`; a picture this film knows nothing about is refused.
        """
        if any(extra.asset_id == asset_id for extra in self.for_themes):
            return None
        if asset_id in self.not_looked_at:
            return "not looked at"
        return next((why for why, ids in self.refused.items() if asset_id in ids), "unknown")

    def without(self, asset_ids: Collection[str]) -> GroupMaterial:
        """What is left once other units took these pictures, without those that look like one."""
        shown = set(asset_ids)
        gone = shown.union(*(self.alike.get(key, ()) for key in shown))
        gone.update(key for key, others in self.alike.items() if not shown.isdisjoint(others))
        return replace(
            self,
            photos=tuple(photo for photo in self.photos if photo.asset_id not in asset_ids),
            extras=tuple(extra for extra in self.extras if extra.asset_id not in gone),
            things=tuple(row for row in self.things if row.asset_id not in gone),
            videos=tuple(video for video in self.videos if video.asset_id not in gone),
            of_themes=tuple(extra for extra in self.of_themes if extra.asset_id not in gone),
            # A run that lost a picture to another unit is one no longer.
            person_runs=tuple(
                run
                for run in self.person_runs
                if not any(row.asset_id in gone for row in run.pictures)
            ),
        )

    def beside_the_faces(self) -> GroupMaterial:
        """What is left beside the run of faces, which needs its pictures and ends in one place."""
        run = self.faces
        return self.without([*(row.asset_id for row in run.pictures), run.last]) if run else self

    def as_record(self) -> dict[str, Any]:
        """The same as JSON values, for the plan the run keeps."""
        return {
            "photos": [_row(photo) for photo in self.photos],
            "extras": [_row(extra) for extra in self.extras],
            "refused": {reason: list(ids) for reason, ids in self.refused.items()},
            "not_looked_at": list(self.not_looked_at),
            "ties": {asset_id: list(ties) for asset_id, ties in self.ties.items()},
        } | self._of_some_films()

    def _of_some_films(self) -> dict[str, Any]:
        """What most films don't have, and their record doesn't name."""
        some = {
            "one_event": self.one_event,
            "people": {key: list(ids) for key, ids in self.people.items()},
            "videos": [_row(video) for video in self.videos],
            "things": [_row(row) for row in self.things],
            "kinds": dict(self.kinds),
            "themes": [asdict(theme) for theme in self.themes],
            "of_themes": [_row(extra) for extra in self.of_themes],
            "bursts": {key: [_row(row) for row in frames] for key, frames in self.bursts.items()},
            "person_runs": [
                {
                    "pictures": [_row(row) for row in run.pictures],
                    "boxes": [list(box) for box in run.boxes],
                }
                for run in self.person_runs
            ],
            "faces": _faces_record(self.faces) if self.faces else None,
            "heads": {key: list(box) for key, box in self.heads.items()},
            "alike": {key: list(others) for key, others in self.alike.items()},
        }
        return {name: value for name, value in some.items() if value}

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> GroupMaterial:
        return cls(
            tuple(FilmPhoto(**_dated(row)) for row in record.get("photos", ())),
            tuple(ExtraPicture(**_dated(row)) for row in record.get("extras", ())),
            {reason: tuple(ids) for reason, ids in record.get("refused", {}).items()},
            tuple(record.get("not_looked_at", ())),
            bool(record.get("one_event")),
            people={key: tuple(ids) for key, ids in record.get("people", {}).items()},
            videos=tuple(ExtraVideo(**_dated(row)) for row in record.get("videos", ())),
            things=tuple(ExtraPicture(**_dated(row)) for row in record.get("things", ())),
            ties={asset_id: tuple(ties) for asset_id, ties in record.get("ties", {}).items()},
            person_runs=tuple(
                PersonRun(
                    tuple(ExtraPicture(**_dated(row)) for row in run["pictures"]),
                    tuple(_box(box) for box in run["boxes"]),
                )
                for run in record.get("person_runs", ())
            ),
            faces=_faces_from(record["faces"]) if record.get("faces") else None,
            heads={key: _box(box) for key, box in record.get("heads", {}).items()},
            themes=tuple(Theme.from_record(row) for row in record.get("themes", ())),
            of_themes=tuple(ExtraPicture(**_dated(row)) for row in record.get("of_themes", ())),
            bursts={
                key: tuple(ExtraPicture(**_dated(row)) for row in frames)
                for key, frames in record.get("bursts", {}).items()
            },
            kinds=dict(record.get("kinds", {})),
            alike={key: tuple(others) for key, others in record.get("alike", {}).items()},
        )


def _faces_record(run: FacesInTime) -> dict[str, Any]:
    return {
        "pictures": [_row(row) for row in run.pictures],
        "last": run.last,
        "places": {key: face.as_record() for key, face in run.places.items()},
    }


def _faces_from(record: Mapping[str, Any]) -> FacesInTime:
    return FacesInTime(
        tuple(ExtraPicture(**_dated(row)) for row in record["pictures"]),
        record["last"],
        {key: Face.from_record(row) for key, row in record["places"].items()},
    )


def _row(picture: FilmPhoto | ExtraPicture | ExtraVideo) -> dict[str, Any]:
    row = asdict(picture) | {"taken": picture.taken.isoformat()}
    if place := row.pop("place", None):
        row["place"] = list(place)
    return row


def _dated(row: Mapping[str, Any]) -> dict[str, Any]:
    dated = {**row, "taken": datetime.fromisoformat(row["taken"])}
    if place := row.get("place"):
        dated["place"] = tuple(place)
    return dated


def shape_of(asset: Asset) -> Shape:
    if asset.width <= 0 or asset.height <= 0:
        return "unknown"
    if asset.width == asset.height:
        return "square"
    return "portrait" if asset.height > asset.width else "landscape"


def plays_without_speech(row: Mapping[str, Any]) -> bool:
    """Whether a shot is a Live Photo that plays and that nobody speaks in. A group has no sound
    and shows its photo, so one whose sound nobody could check doesn't count."""
    return row.get("kind") == "live-motion" and row.get("speech_regions") in ([], ())


def movable_photos(
    cut: Sequence[Mapping[str, Any]], assets: Mapping[str, Asset], moment_of: Mapping[str, str]
) -> tuple[FilmPhoto, ...]:
    """The film's photos that may move into a group, those the owner didn't star first.

    Never a video, a Live Photo somebody may speak in, or one that already shares its screen.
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
        if (row.get("kind") in STILL_KINDS or plays_without_speech(row))
        # Every shot names its screen; one of its own holds that shot alone.
        and len(row.get("slot") or ()) <= 1
        and (asset := assets[row["asset_id"]])
    ]
    return tuple(sorted(photos, key=lambda photo: (photo.starred, photo.position)))


def _box(sides: Sequence[float]) -> Box:
    left, top, right, bottom = map(float, sides)
    return left, top, right, bottom
