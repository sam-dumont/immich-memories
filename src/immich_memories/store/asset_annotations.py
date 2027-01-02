"""Read immutable annotation facts from the configured library database."""

from __future__ import annotations

import json
import string
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from immich_memories.analysis.captions.identity import LLM_CAPTION_PREFIX
from immich_memories.analysis.facts.carrier_eligibility import corroborated_document
from immich_memories.analysis.facts.standing_facts import names_a_person
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.analysis.preparation.heads import PUBLIC_HEAD_VERSIONS
from immich_memories.db import Store
from immich_memories.db.tables import (
    annotation_assets,
    asset_flags,
    asset_people,
    description_fields,
    descriptions,
    face_boxes,
    head_facts,
    motion_bursts,
    pixel_facts,
    pixel_facts_thresholds,
)
from immich_memories.store.batches import id_in, in_chunks
from immich_memories.store.caption_selection import selected_captions


@dataclass(frozen=True)
class StoredPersonFact:
    """One recognized person as recorded by the annotation store."""

    person_id: str
    name: str
    birth_date: date | None


@dataclass(frozen=True)
class StoredFlagFact:
    """One non-exposure warning and its normalized human reason."""

    flag: str
    reason: str
    source: str


@dataclass(frozen=True)
class StoredPixelFacts:
    """Pixel measurements produced by one exact implementation."""

    sharpness: float | None
    brightness: float | None
    contrast: float | None
    dark_fraction: float | None
    bright_fraction: float | None
    needs_rotation: bool
    soft_below: float | None


@dataclass(frozen=True)
class StoredMotionBurstFact:
    """Legacy motion evidence for one Live Photo carrier."""

    burst_id: str
    still_ids: tuple[str, ...]
    duration_seconds: float | None
    beats_a_still: bool


@dataclass(frozen=True)
class StoredAssetAnnotationFacts:
    """The immutable stored half of one asset's annotation evidence."""

    asset_id: str
    people: tuple[StoredPersonFact, ...] = ()
    faces: tuple[FaceBox, ...] = ()
    description: str | None = None
    setting: str | None = None
    exposure: str | None = None
    heads: tuple[tuple[str, str], ...] = ()
    flags: tuple[StoredFlagFact, ...] = ()
    pixel: StoredPixelFacts | None = None
    motion: StoredMotionBurstFact | None = None


@dataclass
class _MutableAssetFacts:
    people: list[StoredPersonFact] = field(default_factory=list)
    faces: list[FaceBox] = field(default_factory=list)
    description: str | None = None
    setting: str | None = None
    exposure: str | None = None
    heads: dict[str, str] = field(default_factory=dict)
    flags: list[StoredFlagFact] = field(default_factory=list)
    pixel: StoredPixelFacts | None = None
    motion: StoredMotionBurstFact | None = None


@dataclass(frozen=True)
class AssetAnnotationFactBatch:
    """A complete store read, or a typed unavailable result with no partial facts."""

    requested_asset_ids: tuple[str, ...]
    facts: tuple[StoredAssetAnnotationFacts, ...]
    unavailable_asset_ids: tuple[str, ...]
    warnings: tuple[str, ...] = ()

    def as_mapping(self) -> Mapping[str, StoredAssetAnnotationFacts]:
        """Return facts in the caller's stable requested order."""
        return {fact.asset_id: fact for fact in self.facts}


def corroborated_people(
    label: str, *, has_face: bool, description: str | None, library_has_faces: bool
) -> str:
    """The public people head's label after it is checked against a face and the caption (#2069).

    The one rule every reader of the head shares, the annotation read and the clip rows a Live
    Photo's shareability reads (`audience.shareability.load_detector_heads`). A library with no
    face data at all leaves the head its own word (#2079).
    """
    if not library_has_faces or label == "none" or has_face:
        return label
    return label if description and names_a_person(description) else "none"


def corroborate_document_heads(
    connection: Connection,
    heads: Mapping[str, dict[str, str]],
    frame_confidence: Mapping[str, float | None],
) -> None:
    """Correct each picture's document head against its frame head, in place (#2544).

    Done once, at the read, before anything downstream reads the document head: the
    annotation read and the clip rows a Live Photo's shareability reads share it, the way
    they share `corroborated_people`. Only the public frame head was measured for it.
    """
    sizes = _sizes(
        connection, [asset_id for asset_id, row in heads.items() if "doc_docling" in row]
    )
    for asset_id, row in heads.items():
        if "doc_docling" in row:
            row["doc_docling"] = corroborated_document(
                row["doc_docling"],
                frame_kind=row.get("frame_kind"),
                frame_confidence=frame_confidence.get(asset_id),
                size=sizes.get(asset_id),
            )


def _sizes(connection: Connection, asset_ids: Sequence[str]) -> dict[str, tuple[int, int]]:
    a = annotation_assets
    rows = _rows(
        connection, sa.select(a.c.asset_id, a.c.width, a.c.height), a.c.asset_id, asset_ids
    )
    return {str(key): (width, height) for key, width, height in rows if width and height}


class AssetAnnotationFactRepository:
    """Read banked facts; a null description producer excludes captions and their fields."""

    def __init__(
        self,
        store: Store,
        *,
        description_model: str | None,
        head_versions: Mapping[str, str],
        pixel_producer_key: str,
        named_now: Collection[str] = frozenset(),
    ) -> None:
        self._store = store
        # The pictures Immich names somebody on right now. A face recognised after `prepare`
        # has no stored box, but it is a face all the same (#2079).
        self._named_now = frozenset(named_now)
        self._description_model = description_model
        self._head_versions = dict(head_versions)
        self._pixel_producer_key = pixel_producer_key

    def facts_for(self, asset_ids: tuple[str, ...]) -> AssetAnnotationFactBatch:
        """Read exact-producer facts for the unique requested asset IDs."""
        ordered_ids = tuple(dict.fromkeys(asset_ids))
        if not ordered_ids:
            raise ValueError("annotation fact read needs at least one asset ID")
        records = {asset_id: _MutableAssetFacts() for asset_id in ordered_ids}
        try:
            with self._store.connect() as connection:
                self._read_facts(connection, ordered_ids, records)
        except (OSError, SQLAlchemyError):
            return AssetAnnotationFactBatch(
                requested_asset_ids=ordered_ids,
                facts=(),
                unavailable_asset_ids=ordered_ids,
                warnings=("!! annotation fact store unavailable",),
            )
        return AssetAnnotationFactBatch(
            requested_asset_ids=ordered_ids,
            facts=tuple(_freeze(asset_id, records[asset_id]) for asset_id in ordered_ids),
            unavailable_asset_ids=(),
        )

    def _read_facts(
        self,
        connection: Connection,
        asset_ids: tuple[str, ...],
        records: dict[str, _MutableAssetFacts],
    ) -> None:
        self._read_people(connection, asset_ids, records)
        self._read_faces(connection, asset_ids, records)
        if self._description_model is not None:
            if self._description_model.startswith(LLM_CAPTION_PREFIX):
                for asset_id, caption in selected_captions(
                    connection, asset_ids, self._description_model
                ).items():
                    records[asset_id].description = caption.envelope.description
                    records[asset_id].setting = caption.envelope.setting
            else:
                self._read_descriptions(connection, asset_ids, records)
                self._read_description_fields(connection, asset_ids, records)
        self._read_flags(connection, asset_ids, records)
        self._read_heads(connection, asset_ids, records)
        self._corroborate_people_head(records)
        self._read_pixels(connection, asset_ids, records)
        self._read_motion(connection, asset_ids, records)

    def _read_people(
        self,
        connection: Connection,
        asset_ids: Sequence[str],
        records: dict[str, _MutableAssetFacts],
    ) -> None:
        p = asset_people
        rows = _rows(
            connection,
            sa.select(p.c.asset_id, p.c.person_name, p.c.person_id, p.c.birth_date),
            p.c.asset_id,
            asset_ids,
        )
        # The order the file's SQL gave: SQLite's lower() and trim() touch ASCII and spaces only.
        rows.sort(
            key=lambda r: (
                r[0],
                _nulls_first(_ascii_lower(r[1].strip(" ")) if r[1] is not None else None),
                *(_nulls_first(value) for value in r[1:]),
            )
        )
        for asset_id, name, person_id, born in rows:
            records[str(asset_id)].people.append(
                StoredPersonFact(
                    person_id=_clean(person_id),
                    name=_clean(name),
                    birth_date=_as_date(born),
                )
            )

    def _read_faces(
        self,
        connection: Connection,
        asset_ids: Sequence[str],
        records: dict[str, _MutableAssetFacts],
    ) -> None:
        b = face_boxes
        rows = _rows(
            connection,
            sa.select(b.c.asset_id, b.c.named, b.c.x1, b.c.y1, b.c.x2, b.c.y2, b.c.person_id),
            b.c.asset_id,
            asset_ids,
        )
        rows.sort(key=lambda r: (r[0], *(_nulls_first(value) for value in r[2:6])))
        for asset_id, named, x1, y1, x2, y2, person_id in rows:
            records[str(asset_id)].faces.append(
                FaceBox(
                    x1=float(x1),
                    y1=float(y1),
                    x2=float(x2),
                    y2=float(y2),
                    named=bool(named),
                    person_id=_clean(person_id) or None,
                )
            )

    def _read_descriptions(
        self,
        connection: Connection,
        asset_ids: Sequence[str],
        records: dict[str, _MutableAssetFacts],
    ) -> None:
        d = descriptions
        rows = _rows(
            connection,
            sa.select(d.c.asset_id, d.c.text).where(d.c.model == self._description_model),
            d.c.asset_id,
            asset_ids,
        )
        for asset_id, text in rows:
            records[str(asset_id)].description = _clean(text) or None

    def _read_description_fields(
        self,
        connection: Connection,
        asset_ids: Sequence[str],
        records: dict[str, _MutableAssetFacts],
    ) -> None:
        d = description_fields
        rows = _rows(
            connection,
            sa.select(d.c.asset_id, d.c.field, d.c.value).where(
                d.c.model == self._description_model
            ),
            d.c.asset_id,
            asset_ids,
        )
        for asset_id, name, value in rows:
            record = records[str(asset_id)]
            cleaned = _clean(value)
            if str(name) == "setting" and cleaned:
                record.setting = cleaned
            elif str(name) == "exposure" and cleaned:
                record.exposure = cleaned

    def _read_flags(
        self,
        connection: Connection,
        asset_ids: Sequence[str],
        records: dict[str, _MutableAssetFacts],
    ) -> None:
        f = asset_flags
        rows = _rows(
            connection,
            sa.select(f.c.asset_id, f.c.flag, f.c.evidence, f.c.source),
            f.c.asset_id,
            asset_ids,
        )
        rows.sort(key=lambda r: tuple(_nulls_first(value) for value in r))
        for asset_id, flag, evidence, source in rows:
            cleaned_source = _clean(source)
            # The owner's clear-hold and never-use act on the gate and the material, never on
            # what a reader is told about the picture (store/owner_decisions.py).
            if "exposure" in cleaned_source.casefold() or cleaned_source == "owner":
                continue
            records[str(asset_id)].flags.append(
                StoredFlagFact(
                    flag=_clean(flag),
                    reason=_flag_reason(evidence),
                    source=cleaned_source,
                )
            )

    def _read_heads(
        self,
        connection: Connection,
        asset_ids: Sequence[str],
        records: dict[str, _MutableAssetFacts],
    ) -> None:
        h = head_facts
        frame_confidence: dict[str, float | None] = {}
        # Split the bind budget between requested IDs and exact head/version pairs.
        for versions in in_chunks(connection, tuple(self._head_versions.items()), per_row=4):
            rows = _rows(
                connection,
                sa.select(h.c.asset_id, h.c.head, h.c.label, h.c.confidence).where(
                    sa.tuple_(h.c.head, h.c.version).in_(versions)
                ),
                h.c.asset_id,
                asset_ids,
                per_row=2,
            )
            for asset_id, head, label, confidence in rows:
                records[str(asset_id)].heads[str(head)] = _clean(label)
                if head == "frame_kind":
                    frame_confidence[str(asset_id)] = _as_float(confidence)
        if self._head_versions.get("frame_kind") == PUBLIC_HEAD_VERSIONS["frame_kind"]:
            corroborate_document_heads(
                connection,
                {asset_id: record.heads for asset_id, record in records.items()},
                frame_confidence,
            )

    def _corroborate_people_head(self, records: dict[str, _MutableAssetFacts]) -> None:
        """#2069: public-v1 almost never says "none"; every reader of its people head trusts it.

        Corroborate once, here, before anything downstream reads a head: a picture counts as
        having people only when it carries a face box, or its caption names a person as
        subject, or Immich names somebody on it now. Otherwise its label is lowered to "none". A
        face box is never overruled, and the owner's own head bank (any other version) is
        trusted as banked.

        #2079: a library with face detection off (or never run) gives every asset in this
        batch the same empty face list, which would otherwise read as "no corroborating box"
        for every one of them -- lowering a real group shot from behind along with genuine
        landscapes. Only a batch where something carries a face box treats a bare one as
        evidence, the same scope `face_evidence` already reads faces over.
        """
        if self._head_versions.get("people") != PUBLIC_HEAD_VERSIONS["people"]:
            return
        faces = {a for a, record in records.items() if record.faces} | (
            self._named_now & records.keys()
        )
        for asset_id, record in records.items():
            label = record.heads.get("people")
            if label is not None:
                record.heads["people"] = corroborated_people(
                    label,
                    has_face=asset_id in faces,
                    description=record.description,
                    library_has_faces=bool(faces),
                )

    def _read_pixels(
        self,
        connection: Connection,
        asset_ids: Sequence[str],
        records: dict[str, _MutableAssetFacts],
    ) -> None:
        t = pixel_facts_thresholds
        soft_below = _as_float(
            connection.execute(
                sa.select(sa.func.min(t.c.value)).where(
                    t.c.name == "sharpness_p10", t.c.producer_key == self._pixel_producer_key
                )
            ).scalar()
        )
        p = pixel_facts
        rows = _rows(
            connection,
            sa.select(
                p.c.asset_id,
                p.c.sharpness,
                p.c.brightness,
                p.c.contrast,
                p.c.dark_fraction,
                p.c.bright_fraction,
                p.c.needs_rotation,
            ).where(p.c.producer_key == self._pixel_producer_key),
            p.c.asset_id,
            asset_ids,
        )
        for asset_id, sharpness, brightness, contrast, dark, bright, rotated in rows:
            records[str(asset_id)].pixel = StoredPixelFacts(
                sharpness=_as_float(sharpness),
                brightness=_as_float(brightness),
                contrast=_as_float(contrast),
                dark_fraction=_as_float(dark),
                bright_fraction=_as_float(bright),
                needs_rotation=bool(rotated),
                soft_below=soft_below,
            )

    def _read_motion(
        self,
        connection: Connection,
        asset_ids: Sequence[str],
        records: dict[str, _MutableAssetFacts],
    ) -> None:
        m = motion_bursts
        rows = _rows(
            connection,
            sa.select(
                m.c.asset_id, m.c.burst_id, m.c.still_ids, m.c.duration_seconds, m.c.beats_a_still
            ),
            m.c.asset_id,
            asset_ids,
        )
        for asset_id, burst_id, still_ids, duration, beats in rows:
            records[str(asset_id)].motion = StoredMotionBurstFact(
                burst_id=_clean(burst_id),
                still_ids=_json_strings(still_ids),
                duration_seconds=_as_float(duration),
                beats_a_still=bool(beats),
            )


def _rows(
    connection: Connection,
    query: sa.Select,
    key: sa.ColumnElement,
    asset_ids: Sequence[str],
    *,
    per_row: int = 1,
) -> list[Any]:
    rows: list[Any] = []
    for chunk in in_chunks(connection, asset_ids, per_row=per_row):
        result = connection.execute(query.where(id_in(connection, key, chunk)))
        for batch in result.partitions(256):
            rows.extend(batch)
    return rows


def _nulls_first(value: object) -> tuple[bool, object]:
    # SQLite orders NULL before every value; a missing value never compares with a present one.
    return (value is not None, value if value is not None else 0)


def _ascii_lower(value: str) -> str:
    return value.translate(_ASCII_LOWER)


_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def _freeze(asset_id: str, record: _MutableAssetFacts) -> StoredAssetAnnotationFacts:
    return StoredAssetAnnotationFacts(
        asset_id=asset_id,
        people=tuple(record.people),
        faces=tuple(record.faces),
        description=record.description,
        setting=record.setting,
        exposure=record.exposure,
        heads=tuple(sorted(record.heads.items())),
        flags=tuple(sorted(record.flags, key=lambda item: (item.flag, item.reason, item.source))),
        pixel=record.pixel,
        motion=record.motion,
    )


def _flag_reason(value: object) -> str:
    try:
        payload = json.loads(str(value or ""))
    except (TypeError, ValueError):
        return ""
    return _clean(payload.get("reason")) if isinstance(payload, dict) else ""


def _json_strings(value: object) -> tuple[str, ...]:
    try:
        payload = json.loads(str(value or "[]"))
    except (TypeError, ValueError):
        return ()
    if not isinstance(payload, list):
        return ()
    return tuple(str(item) for item in payload if str(item).strip())


def _as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _as_float(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float, str)) else None


def _clean(value: object) -> str:
    return " ".join(str(value or "").split())
