"""Pydantic models for Immich API responses."""

from __future__ import annotations

import logging
import operator
from contextlib import suppress
from datetime import UTC, datetime, timedelta, timezone
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

logger = logging.getLogger(__name__)

# Immich ids are UUID-shaped. These ids also build filesystem paths in the caches, so a
# hostile or broken server's `../../` in one is refused at the parse, the same pattern
# the web routes gate ids with (`web/media.py`).
ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"

# A name Immich may send as null: documented nullable from 4.0, sent as null from 5.
# An unnamed person or user reads as "", as Immich 3 sends it.
NullableName = Annotated[str, BeforeValidator(lambda value: "" if value is None else value)]

# Real zones sit between UTC-12 and UTC+14; a local clock a whole day from the instant is
# broken metadata, not a zone, and `timezone` refuses it anyway.
_NO_ZONE_IS_THIS_FAR = timedelta(hours=24)


def _parse_duration_seconds(value: Any) -> float | None:
    """Normalize v2 duration strings and v3 duration milliseconds to seconds."""
    if value is None:
        return None
    if isinstance(value, bool):
        logger.debug("Unable to parse asset duration: %r", value)
        return None
    if isinstance(value, int):
        return value / 1000
    if isinstance(value, float):
        return value
    if not isinstance(value, str):
        logger.debug("Unable to parse asset duration: %r", value)
        return None
    with suppress(ValueError):
        # v2 formats are typically HH:MM:SS.mmm, MM:SS.mmm, or seconds.
        parts = value.split(":")
        if len(parts) == 3:
            hours, minutes, seconds = parts
            return float(hours) * 3600 + float(minutes) * 60 + float(seconds)
        if len(parts) == 2:
            minutes, seconds = parts
            return float(minutes) * 60 + float(seconds)
        if len(parts) == 1:
            return float(value)
    logger.debug("Unable to parse asset duration: %r", value)
    return None


class AssetType(StrEnum):
    """Asset type enumeration."""

    IMAGE = "IMAGE"
    VIDEO = "VIDEO"
    AUDIO = "AUDIO"
    OTHER = "OTHER"


class ExifInfo(BaseModel):
    """EXIF metadata for an asset."""

    make: str | None = None
    model: str | None = None
    exposure_time: str | None = Field(default=None, alias="exposureTime")
    f_number: float | None = Field(default=None, alias="fNumber")
    iso: int | None = None
    focal_length: float | None = Field(default=None, alias="focalLength")
    latitude: float | None = None
    longitude: float | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    # The place a viewer is shown, resolved once where a film's pictures arrive (#1591): the
    # city/town OpenStreetMap names when geocoding is on and answered. `city` stays Immich's own,
    # which is what Immich's search and the place rules match on. Read it through `shown_city`.
    place_name: str | None = None
    date_time_original: datetime | None = Field(default=None, alias="dateTimeOriginal")
    # None, or "UTC", where the file itself doesn't say.
    time_zone: str | None = Field(default=None, alias="timeZone")
    lens_model: str | None = Field(default=None, alias="lensModel")
    file_size_in_byte: int | None = Field(default=None, alias="fileSizeInByte")

    model_config = ConfigDict(populate_by_name=True)


class Place(BaseModel):
    """A town or village of Immich's own place list."""

    name: str
    latitude: float
    longitude: float


class Person(BaseModel):
    """Person identified in Immich."""

    # No id pattern here: the store's own people carry `manual:`-prefixed ids
    # (`free_text/pool.py`), and a person id reaches the filesystem only through the
    # web routes' own gate and the thumbnail cache's resolve check.
    id: str
    name: NullableName = ""
    birth_date: datetime | None = Field(default=None, alias="birthDate")
    thumbnail_path: str | None = Field(default=None, alias="thumbnailPath")
    is_hidden: bool = Field(default=False, alias="isHidden")
    updated_at: datetime | None = Field(default=None, alias="updatedAt")
    # Nested face bboxes (returned by /api/assets/{id}, not search)
    faces: list[AssetFace] = Field(default_factory=list)

    model_config = ConfigDict(populate_by_name=True)


class PeopleAccess(BaseModel):
    """An explicit upstream grant, distinct from permission to read an asset."""

    person_id: str = Field(alias="personId")
    shared_by_id: str = Field(alias="sharedById")
    shared_with_id: str = Field(alias="sharedWithId")
    role: Literal["read", "write", "admin"]


class StackAssetRef(BaseModel):
    """One member of a stack, as GET /stacks lists it."""

    id: str


class Stack(BaseModel):
    """A mobile auto-stack (an edit and its original, #31082) or a user-made one.

    `primary_asset_id` is the first id a stack was created with; Immich's mobile
    app lists the edit first, so the primary is the edit, not the original.
    """

    id: str
    primary_asset_id: str = Field(alias="primaryAssetId")
    assets: list[StackAssetRef] = Field(default_factory=list)

    model_config = ConfigDict(populate_by_name=True)


class AssetFace(BaseModel):
    """Face detected in an asset."""

    id: str = Field(pattern=ID_PATTERN)
    person: Person | None = None
    bounding_box_x1: int = Field(default=0, alias="boundingBoxX1")
    bounding_box_y1: int = Field(default=0, alias="boundingBoxY1")
    bounding_box_x2: int = Field(default=0, alias="boundingBoxX2")
    bounding_box_y2: int = Field(default=0, alias="boundingBoxY2")
    # Image dimensions the bbox was computed on (thumbnail, not original)
    image_width: int = Field(default=0, alias="imageWidth")
    image_height: int = Field(default=0, alias="imageHeight")

    model_config = ConfigDict(populate_by_name=True)

    @property
    def center(self) -> tuple[float, float]:
        """Get center point of the bounding box."""
        return (
            (self.bounding_box_x1 + self.bounding_box_x2) / 2,
            (self.bounding_box_y1 + self.bounding_box_y2) / 2,
        )

    @property
    def area(self) -> int:
        """Calculate area of the bounding box."""
        return abs(
            (self.bounding_box_x2 - self.bounding_box_x1)
            * (self.bounding_box_y2 - self.bounding_box_y1)
        )


class SmartInfo(BaseModel):
    """Immich object detection results."""

    objects: list[str] | None = None


class Asset(BaseModel):
    """An asset (photo or video) from Immich."""

    id: str = Field(pattern=ID_PATTERN)
    device_asset_id: str = Field(default="", alias="deviceAssetId")
    owner_id: str = Field(default="", alias="ownerId")
    device_id: str = Field(default="", alias="deviceId")
    type: AssetType
    original_path: str = Field(default="", alias="originalPath")
    original_file_name: str = Field(default="", alias="originalFileName")
    original_mime_type: str | None = Field(default=None, alias="originalMimeType")
    thumbhash: str | None = None
    file_created_at: datetime = Field(alias="fileCreatedAt")
    file_modified_at: datetime = Field(alias="fileModifiedAt")
    local_date_time: datetime | None = Field(default=None, alias="localDateTime")
    updated_at: datetime = Field(alias="updatedAt")
    is_favorite: bool = Field(default=False, alias="isFavorite")
    is_archived: bool = Field(default=False, alias="isArchived")
    # WHY: Immich's four-way visibility (timeline/archive/hidden/locked) is not
    # the same gate as isArchived, which stays false for hidden assets. The
    # default metadata search returns `hidden` unasked. Defaults to "timeline"
    # so a server too old to send the field is read as ordinary, which is what
    # it is -- the locked folder postdates it.
    visibility: str = Field(default="timeline")
    is_trashed: bool = Field(default=False, alias="isTrashed")
    # WHY: absent on a server older than 2.5 (isEdited shipped with the image
    # editor); absent reads as False, which is what every asset on such a server
    # actually is -- its editor cannot exist yet.
    is_edited: bool = Field(default=False, alias="isEdited")
    duration_seconds: float | None = None
    # WHY: width/height from search API — needed for resolution filtering
    # BEFORE download. Without these, all non-favorites report 0×0 and get dropped.
    width: int = Field(default=0)
    height: int = Field(default=0)
    exif_info: ExifInfo | None = Field(default=None, alias="exifInfo")
    people: list[Person] = Field(default_factory=list)
    faces: list[AssetFace] = Field(default_factory=list)
    checksum: str | None = None
    live_photo_video_id: str | None = Field(
        default=None, alias="livePhotoVideoId", pattern=ID_PATTERN
    )
    smart_info: SmartInfo | None = None
    # Ours, not Immich's: the selected accounts that can open this asset, its owner's
    # first (#1500). Empty on a run that names no accounts, and then left out of every
    # dump, so a primary-only snapshot or digest reads exactly as it always has.
    access_accounts: tuple[str, ...] = Field(default=(), exclude_if=operator.not_)

    model_config = ConfigDict(populate_by_name=True)

    @property
    def is_live_photo(self) -> bool:
        return self.live_photo_video_id is not None

    # WHY: Immich returns null for width/height on some assets (live photo
    # video components). Pydantic rejects None for int fields — coerce to 0.
    @field_validator("width", "height", mode="before")
    @classmethod
    def coerce_null_dimensions(cls, v: Any) -> int:
        """Coerce None dimensions to 0."""
        if v is None:
            return 0
        return int(v)

    @field_validator("type", mode="before")
    @classmethod
    def parse_type(cls, v: Any) -> AssetType:
        """Parse asset type from string."""
        if isinstance(v, AssetType):
            return v
        if isinstance(v, str):
            try:
                return AssetType(v.upper())
            except ValueError:
                return AssetType.OTHER
        return AssetType.OTHER

    @property
    def is_video(self) -> bool:
        """Check if this asset is a video."""
        return self.type == AssetType.VIDEO

    @model_validator(mode="before")
    @classmethod
    def normalize_wire_duration(cls, value: Any) -> Any:
        """Convert only Immich's wire ``duration`` key to normalized seconds."""
        if isinstance(value, dict) and "duration" in value:
            normalized = dict(value)
            normalized["duration_seconds"] = _parse_duration_seconds(normalized.pop("duration"))
            return normalized
        return value

    @property
    def local_taken_at(self) -> datetime:
        """The capture instant, told on the clock the picture was taken by.

        Immich sends ``localDateTime`` as the digits the phone showed, labelled UTC; its
        difference from ``fileCreatedAt`` is the zone the picture was taken in. The result
        is the same instant (order and gaps stay exact) whose ``date()``, ``year`` and
        ``hour`` are the ones Immich's timeline files the picture under: a 20:30 New Year's
        Eve party eight hours behind UTC is on 31 December, not on the UTC 1 January (#2355).

        Without a local clock, or with one a day or more away from the instant (no zone is),
        the UTC instant stands.
        """
        taken = self.file_created_at
        local = self.local_date_time
        if local is None:
            return taken
        instant = taken if taken.tzinfo is not None else taken.replace(tzinfo=UTC)
        offset = local.replace(tzinfo=UTC) - instant
        if abs(offset) >= _NO_ZONE_IS_THIS_FAR:
            return taken
        return instant.astimezone(timezone(offset))

    @property
    def year(self) -> int:
        """The year on the picture's own clock."""
        return self.local_taken_at.year

    @property
    def month(self) -> int:
        """The month on the picture's own clock."""
        return self.local_taken_at.month


class SearchResult(BaseModel):
    """Search result from Immich API."""

    assets: dict[str, list[Asset]] = Field(default_factory=dict)
    total: int = 0
    next_page: str | None = Field(default=None, alias="nextPage")

    model_config = ConfigDict(populate_by_name=True)

    @property
    def all_assets(self) -> list[Asset]:
        """Get all assets from all buckets."""
        result = []
        for assets in self.assets.values():
            result.extend(assets)
        return result


class TimeBucket(BaseModel):
    """Time bucket for timeline queries."""

    count: int
    time_bucket: str = Field(alias="timeBucket")

    model_config = ConfigDict(populate_by_name=True)


class ServerInfo(BaseModel):
    """Immich server information."""

    major: int
    minor: int
    patch: int
    prerelease: int | str | None = None

    model_config = ConfigDict(populate_by_name=True)

    @property
    def version_string(self) -> str:
        """Return the server version in display form."""
        return f"{self.major}.{self.minor}.{self.patch}"


class UserInfo(BaseModel):
    """Current user information."""

    id: str
    email: str
    cluster_group_id: str | None = Field(default=None, alias="clusterGroupId")
    name: NullableName = ""
    model_config = ConfigDict(populate_by_name=True)


class SearchAssetsResult(BaseModel):
    """Assets portion of search result."""

    total: int = 0
    count: int = 0
    items: list[Asset] = Field(default_factory=list)
    # Immich sends the page number as a string, but takes it back only as an integer: a
    # pager that echoed the string got a 400 (#2338). Typed as a number here, no pager can.
    next_page: int | None = Field(default=None, alias="nextPage")

    model_config = ConfigDict(populate_by_name=True)

    @field_validator("next_page", mode="before")
    @classmethod
    def page_number(cls, value: Any) -> Any:
        """Immich's string page number as an int; an empty one means there is no next page."""
        if isinstance(value, str):
            return int(value) if value.strip() else None
        return value

    @field_validator("items", mode="before")
    @classmethod
    def skip_unsafe_identifiers(cls, value: Any) -> Any:
        """Drop unsafe records without losing the page or its pagination token."""
        if not isinstance(value, list):
            return value
        assets = []
        for item in value:
            try:
                assets.append(Asset.model_validate(item))
            except ValidationError as exc:
                errors = exc.errors(include_input=False)
                if not all(
                    error["type"] == "string_pattern_mismatch"
                    and error.get("ctx", {}).get("pattern") == ID_PATTERN
                    for error in errors
                ):
                    raise
                # Never log the rejected identifier, payload or validation exception.
                logger.warning("Skipping an Immich search result with an unsafe identifier")
        return assets


class MetadataSearchResult(BaseModel):
    """Result from metadata search."""

    assets: SearchAssetsResult = Field(default_factory=SearchAssetsResult)

    model_config = ConfigDict(populate_by_name=True)

    @property
    def all_assets(self) -> list[Asset]:
        """Get all assets from the search result."""
        return self.assets.items

    @property
    def next_page(self) -> int | None:
        """The next page's number, or None on the last page."""
        return self.assets.next_page

    @property
    def total(self) -> int:
        """Get total count of matching assets."""
        return self.assets.total


class VideoClipInfo(BaseModel):
    """Information about a video clip for processing."""

    asset: Asset
    local_path: str | None = None
    duration_seconds: float = 0
    width: int = 0
    height: int = 0
    bitrate: int = 0
    fps: float = 0
    codec: str = ""
    rotation: int = 0  # Rotation metadata (0, 90, 180, 270) - affects displayed orientation
    # HDR metadata
    color_transfer: str | None = None  # e.g., "smpte2084" (HDR10), "arib-std-b67" (HLG)
    color_primaries: str | None = None  # e.g., "bt2020"
    bit_depth: int | None = None  # 8, 10, 12

    # Live Photo burst: video IDs + trim points + shutter timestamps for merging
    live_burst_video_ids: list[str] | None = None
    live_burst_trim_points: list[tuple[float, float]] | None = None
    live_burst_shutter_timestamps: list[float] | None = None  # epoch seconds per clip
    live_burst_still_ids: list[str] | None = None  # still assets merged into this clip
    # Complete still lineage may include empty source slices omitted from the render arrays.
    live_burst_material: dict[str, Any] | None = None
    # Explicit editorial certification; legacy merging retains its existing behavior.
    editorial_live_manifest: dict[str, Any] | None = None

    # LLM Content Analysis results (populated during pipeline analysis)
    llm_description: str | None = None  # Brief description of what's happening
    llm_category: str | None = None  # people | animal | landscape | object
    llm_emotion: str | None = None  # Detected emotional tone (happy, calm, excited, etc.)
    llm_quality: float | None = None  # Score 0-1 for visual quality

    @property
    def resolution(self) -> tuple[int, int]:
        """Get resolution as (width, height) tuple."""
        return (self.width, self.height)

    @property
    def displayed_width(self) -> int:
        """Get displayed width (accounting for rotation)."""
        if self.rotation in (90, 270):
            return self.height
        return self.width

    @property
    def displayed_height(self) -> int:
        """Get displayed height (accounting for rotation)."""
        if self.rotation in (90, 270):
            return self.width
        return self.height

    @property
    def is_portrait(self) -> bool:
        """Check if video is portrait orientation (accounting for rotation)."""
        return self.displayed_height > self.displayed_width

    @property
    def is_hdr(self) -> bool:
        """Check if video is HDR based on color transfer function."""
        hdr_transfers = {"smpte2084", "arib-std-b67", "smpte428"}  # HDR10, HLG, DCI-P3
        return self.color_transfer in hdr_transfers if self.color_transfer else False


def asset_of(source: Asset | VideoClipInfo) -> Asset:
    """The Asset inside a source, whichever representation the pool carries."""
    return source.asset if isinstance(source, VideoClipInfo) else source
