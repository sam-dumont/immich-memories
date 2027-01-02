"""When an empty indoor view or an object has no place in an automatic film."""

from dataclasses import replace

import cv2
import numpy as np

from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.film.material import source_exclusions
from immich_memories.analysis.stories.rule_reader import NoModelJudge
from tests.test_extra_pictures import film, library, shots, usable


def _excluded(source, preview=None):
    ports = StructurePlannerPorts(judge=NoModelJudge(), thumbnail_hash=None, cached_preview=preview)
    return set(source_exclusions(source, ports, source.annotations))


def _describe(source, key, *, frame_kind="place_or_scenery", **changes):
    row = source.audience_annotations[key]
    heads = (
        dict(row.heads)
        | {
            "frame_kind": frame_kind,
            "location": "indoor",
            "people": "none",
            "activity": "working",
        }
        | changes
    )
    source.audience_annotations[key] = replace(row, heads=tuple(heads.items()), description=None)
    source.annotations[key] = " | ".join(f"{head}={value}" for head, value in heads.items())


def test_repeated_empty_work_rooms_cannot_refill_one_another_or_return_as_extras(tmp_path):
    source = library(tmp_path)
    opening = shots(film(source))[0][0]
    room = next(ids for ids in source.moment_asset_ids.values() if opening in ids)
    for key in room:
        source.assets[key].is_favorite = False
        _describe(source, key)
    assert _excluded(source) == set(room)
    result = film(source)
    assert not set(room).intersection(usable(result))
    assert not set(room).intersection(key for key, _ in shots(result))
    assert shots(result)


def test_a_star_keeps_the_view_except_for_a_repeated_object_in_a_private_facility(tmp_path):
    source = library(tmp_path)
    keys = next(iter(source.moment_asset_ids.values()))
    star, other, view = keys
    for key in keys:
        _describe(source, key, frame_kind="lone_everyday_object", venue="private_facility")
    source.assets[star].is_favorite = True
    source.assets[view].is_favorite = True
    _describe(source, view)
    assert _excluded(source) == {star, other}
    assert _excluded(replace(source, owner_required_asset_ids=(star,))) == {other}
    assert not _excluded(replace(source, case=replace(source.case, album_ref="chosen")))
    pool = replace(
        source,
        case=replace(source.case, pool_subject="Work in progress"),
        intent=replace(source.intent, pool_is_subject=True),
    )
    assert not _excluded(pool)
    _describe(source, other, activity="celebration")
    assert not _excluded(source)


def _item():
    image = np.full((360, 480, 3), (55, 96, 143), dtype=np.uint8)
    cv2.rectangle(image, (110, 50), (370, 310), (171, 90, 8), -1)
    cv2.circle(image, (230, 160), 52, (80, 20, 120), -1)
    return cv2.imencode(".jpg", image)[1].tobytes()


def test_a_record_needs_visual_evidence_of_an_isolated_object(tmp_path):
    source = library(tmp_path, pictures=1)
    record, scene, unreadable, meal, cake, person, starred = list(source.assets)[:7]
    for key in (record, scene, unreadable, meal, cake, person, starred):
        source.assets[key].is_favorite = key == starred
        _describe(source, key, frame_kind="meaningful_record", activity="other")
    for key, activity in ((meal, "eating-drinking"), (cake, "celebration")):
        _describe(source, key, frame_kind="meaningful_record", activity=activity)
    _describe(source, person, frame_kind="meaningful_record", people="one")
    item = _item()
    pictures = dict.fromkeys(source.assets, item)
    pictures[unreadable] = b"bad"
    pictures[scene] = cv2.imencode(".jpg", np.full((200, 200, 3), 110, np.uint8))[1].tobytes()
    assert not _excluded(source)
    assert _excluded(source, pictures.get) == {record}
    pinned = replace(source, owner_required_asset_ids=(record,))
    assert not _excluded(pinned, pictures.get)


def test_a_record_or_a_room_beside_people_can_be_part_of_the_occasion(tmp_path):
    source = library(tmp_path, pictures=4)
    record, room, another, _people = next(iter(source.moment_asset_ids.values()))
    source.assets[record].is_favorite = False
    _describe(source, record, frame_kind="meaningful_record")
    _describe(source, room)
    _describe(source, another)
    assert not _excluded(source, {record: _item()}.get)


def test_one_private_reading_alone_cannot_overrule_a_star(tmp_path):
    source = library(tmp_path, pictures=2)
    star, other = next(iter(source.moment_asset_ids.values()))
    source.assets[star].is_favorite = True
    _describe(source, star, frame_kind="lone_everyday_object", venue="private_facility")
    _describe(source, other, frame_kind="lone_everyday_object")
    assert star not in _excluded(source)


def test_a_work_view_needs_another_reading_of_an_empty_room(tmp_path):
    source = library(tmp_path, pictures=2)
    view, other = next(iter(source.moment_asset_ids.values()))
    source.assets[view].is_favorite = False
    _describe(source, view)
    _describe(source, other, activity="other")
    assert not _excluded(source)
    _describe(source, other, frame_kind="empty_room_ceiling_or_floor", activity="other")
    assert _excluded(source) == {view, other}
