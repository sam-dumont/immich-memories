"""Shared slots free screen time, and selection spends it on more of the period (#2468).

A pair or trio shows its shots for the longest one's time, so selection counts the cut
as it will show on screen. The time a slot frees goes to further distinct moments through
the same rules as any other shot: a frame the duplicate checks refuse never comes in to
fill it, and no slot puts two takes of one picture side by side.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import date, timedelta

import numpy as np

from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.selection.screen_time import ScreenTime
from immich_memories.analysis.selection.slot_repeats import SlotRepeats
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.processing.shot_layout import SHARED_PAGE_SHARE, FilmScreen
from immich_memories.processing.slot_timing import ENTRANCES
from tests.editorial_film_fixtures import Day, film_source

MAY = (date(2030, 5, 1), date(2030, 5, 31))
BEACH = (46.10, -1.40, "Beach Town", "Farland")
LANDSCAPE = FilmScreen((1920, 1080), "blur")


def _apart(asset_id):
    return hashlib.sha256(asset_id.encode()).hexdigest()[:16]


def _portrait_day(tmp_path, *, screen):
    days = [Day(date(2030, 5, day), f"Beach day {day}", BEACH, moments=6) for day in range(10, 16)]
    source = film_source(
        tmp_path, days, seconds=60, span=MAY, pictures=12, picture_gap=timedelta(minutes=3)
    )
    for asset in source.assets.values():
        asset.width, asset.height = 1536, 2048
    return replace(source, film_screen=screen)


def _plan(source, thumbnail_hash=_apart):
    ports = StructurePlannerPorts(
        judge=NoModelJudge(), thumbnail_hash=thumbnail_hash, rules=RuleStructureReader(source)
    )
    return plan_structure(source, ports).plan


def _slot_record(source) -> dict:
    return json.loads(
        (source.artifact_dir / "derived-decisions" / "slot-repeats.private.json").read_text()
    )


def test_the_time_shared_slots_free_goes_to_more_moments(tmp_path):
    alone = _plan(_portrait_day(tmp_path / "alone", screen=None))
    shared_source = _portrait_day(tmp_path / "shared", screen=LANDSCAPE)
    shared = _plan(shared_source)

    record = _slot_record(shared_source)
    pages = record["shots"] - sum(len(slot) - 1 for slot in record["slots"])
    assert record["slots"]
    assert len(record["slots"]) <= pages * SHARED_PAGE_SHARE
    # Each slot's entrance is on the record, never the same twice in a row.
    assert len(record["entrances"]) == len(record["slots"])
    assert set(record["entrances"]) <= set(ENTRANCES)
    assert all(a != b for a, b in zip(record["entrances"], record["entrances"][1:], strict=False))
    # Each slot lets one more shot in (two for a trio), within the same content budget.
    assert len(shared["carriers"]) > len(alone["carriers"])
    assert record["screen_seconds"] < record["seconds"]
    # The slots' way in and out is counted: the film is no longer than without them, and
    # as near its target.
    realized = shared["duration_realization"]
    assert record["screen_seconds"] <= sum(row["seconds"] for row in alone["carriers"])
    assert realized["status"] == "near_target"
    assert (
        record["screen_seconds"] - realized["content_budget_seconds"]
        <= realized["near_target_tolerance_seconds"]
    )


def test_a_frame_the_duplicate_checks_refuse_never_fills_a_slot_s_time(tmp_path):
    source = _portrait_day(tmp_path, screen=LANDSCAPE)

    plan = _plan(source, lambda _asset: "0f0f0f0f0f0f0f0f")

    # Every frame hashes alike: the film keeps one per story, however much time is free.
    stories = {c["story_episode"] for c in plan["carriers"]}
    assert len(plan["carriers"]) == len(stories)


def test_two_takes_of_one_picture_are_marked_so_they_never_share_a_slot():
    hashes = {"a": "0f0f0f0f0f0f0f0f", "b": "0f0f0f0f0f0f0f0e", "c": "f0f0f0f0f0f0f0f0"}
    prints = {"a": np.array([1.0, 0.0]), "b": np.array([1.0, 0.1]), "c": np.array([0.0, 1.0])}
    carriers = [
        {"asset_id": "a", "taken": "2030-05-10T10:00:00"},
        {"asset_id": "b", "taken": "2030-05-10T10:00:05"},
        {"asset_id": "c", "taken": "2030-05-10T10:01:00"},
    ]

    readings = SlotRepeats(hashes.get, prints.get).mark(carriers)

    assert [c["repeats"] for c in carriers] == [["b"], ["a"], []]
    first = next(r for r in readings if {r.first, r.second} == {"a", "b"})
    assert first.hash_distance == 1 and first.scene_similarity > 0.99


def test_a_scene_print_alone_marks_a_repeat():
    prints = {"a": np.array([1.0, 0.2]), "b": np.array([1.0, 0.0])}
    carriers = [
        {"asset_id": "a", "taken": "2030-05-10T10:00:00"},
        {"asset_id": "b", "taken": "2030-05-10T10:03:00"},
    ]

    SlotRepeats(None, prints.get).mark(carriers)

    assert carriers[0]["repeats"] == ["b"]


def test_without_a_film_screen_the_cut_s_seconds_add_up():
    carriers = [
        {"asset_id": "a", "taken": "2030-05-10T10:00:00", "seconds": 3.0},
        {"asset_id": "b", "taken": "2030-05-10T10:01:00", "seconds": 4.0},
    ]

    assert ScreenTime().seconds(carriers) == 7.0


def test_each_kept_shot_carries_the_slot_the_render_will_show_it_in(tmp_path):
    source = _portrait_day(tmp_path, screen=LANDSCAPE)

    plan = _plan(source)

    record = _slot_record(source)
    slots = {tuple(row["slot"]) for row in plan["carriers"]}
    assert sorted(slot for slot in slots if len(slot) > 1) == sorted(
        tuple(slot) for slot in record["slots"]
    )
    assert all(row["asset_id"] in row["slot"] for row in plan["carriers"])


def test_selection_counts_no_slot_whose_crops_would_cut_a_face(tmp_path):
    source = _portrait_day(tmp_path, screen=LANDSCAPE)
    asked: list[str] = []

    def faces(asset):
        asked.append(asset.id)
        # A face in opposite corners of the frame: no cell's crop keeps both.
        return ((0.02, 0.02, 0.08, 0.08), (0.92, 0.92, 0.98, 0.98))

    ports = StructurePlannerPorts(
        judge=NoModelJudge(),
        thumbnail_hash=_apart,
        rules=RuleStructureReader(source),
        face_boxes=faces,
    )
    plan = plan_structure(source, ports).plan

    assert _slot_record(source)["slots"] == []
    assert all(row["slot"] == [row["asset_id"]] for row in plan["carriers"])
    assert asked
