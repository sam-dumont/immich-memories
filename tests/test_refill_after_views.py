"""Freed view time belongs to a distinct moment that can pass the film's gates."""

from dataclasses import replace
from datetime import timedelta

import pytest

from immich_memories.analysis.selection.unused_reasons import CROWDED, SPENT
from immich_memories.api.models import Person
from immich_memories.processing.editorial_timing import build_editorial_timing_policy
from tests.editorial_film_fixtures import SEASIDE, Day, film_source
from tests.test_editorial_depth_fill import _apart, _camera_clip, _run
from tests.test_editorial_shared_slot_selection import LANDSCAPE
from tests.test_waiting_moments import MAY, _plan


def _walk(tmp_path):
    return film_source(
        tmp_path,
        [Day(MAY[0], "Walk", SEASIDE, moments=15)],
        seconds=40,
        span=MAY,
        moment_gap=timedelta(minutes=30),
    )


def _mark_views(source, chosen):
    for key in source.assets:
        source.annotations[key] += " | people=" + ("none" if key in chosen[1:-1] else "one")


def test_a_story_can_use_its_freed_time_for_more_than_the_two_end_pictures(tmp_path):
    source = _walk(tmp_path)
    full = _plan(source)
    chosen = [shot["asset_id"] for shot in full["carriers"]]
    _mark_views(source, chosen)
    cut = _plan(source)
    shots = cut["carriers"]
    added = {s["asset_id"] for s in shots} - set(chosen)

    assert len(added) >= 2
    assert added.isdisjoint(cut["left_out"])
    assert all(full["left_out"][key] == SPENT for key in added)
    assert len({s["moment"] for s in shots}) == len(shots)
    assert {chosen[0], chosen[-1]} <= {s["asset_id"] for s in shots}
    assert sum("people=none" in s["line"] for s in shots) == 3
    assert cut["duration_realization"]["status"] == "near_target"
    assert cut["content_seconds"] <= cut["content_cap_seconds"]


def test_a_place_can_reclaim_a_released_slot_without_taking_over_the_film(tmp_path):
    town = (*SEASIDE[:2], "Town", SEASIDE[3])
    stops = dict.fromkeys((0, 1, 2, 12, 16, 17), town)
    source = film_source(
        tmp_path,
        [Day(MAY[0], "Walk", SEASIDE, moments=18, moment_where=stops)],
        seconds=40,
        span=MAY,
        moment_gap=timedelta(minutes=30),
    )
    full = _plan(source)
    chosen = [shot["asset_id"] for shot in full["carriers"]]
    _mark_views(source, chosen)
    cut = _plan(source)
    added = {s["asset_id"] for s in cut["carriers"]} - set(chosen)

    # The town already holds two of its three places in the surviving cut.
    assert sum("at Town," in source.annotations[key] for key in added) == 1
    assert all(full["left_out"][key] == CROWDED for key in added)
    assert sum("at Town," in s["line"] for s in cut["carriers"]) == 3
    assert cut["duration_realization"]["status"] == "editorial_shortfall"


@pytest.mark.parametrize("name", ["Robin", None])
def test_named_faces_count_in_waiting_pictures_and_unidentified_faces_do_not(tmp_path, name):
    source = _walk(tmp_path)
    full = _plan(source)
    chosen = [shot["asset_id"] for shot in full["carriers"]]
    _mark_views(source, chosen)
    waiting = list(full["left_out"])
    for key in waiting:
        source.annotations[key] = source.annotations[key].replace("people=one", "people=none")
        source.assets[key].people = [Person(id=f"person-{key}", name=name)]

    cut = _plan(source)
    added = [s for s in cut["carriers"] if s["asset_id"] not in chosen]
    assert bool(added) == bool(name)
    assert all(s["known_people"] for s in added)
    assert all(s["asset_id"] not in cut["left_out"] for s in added)


def test_a_repeat_and_a_dark_picture_leave_their_time_unused(tmp_path):
    source = _walk(tmp_path)
    full = _plan(source)
    chosen = [shot["asset_id"] for shot in full["carriers"]]
    _mark_views(source, chosen)
    repeat, *dark = full["left_out"]
    for key in dark:
        source.annotations[key] += " | DARK"

    cut = _run(source, lambda key: _apart(chosen[0] if key == repeat else key))
    assert len(cut["carriers"]) == 5
    assert {s["asset_id"] for s in cut["carriers"]} <= set(chosen)
    assert cut["duration_realization"]["status"] == "editorial_shortfall"


def test_retiming_counts_the_actual_shared_screens_after_a_refill(tmp_path):
    source = _walk(tmp_path)
    timing = build_editorial_timing_policy(
        config=source.config, target_seconds=40, memory_type="monthly_highlights"
    )
    source = replace(source, render_timing=timing, film_screen=LANDSCAPE)
    for n, asset in enumerate(source.assets.values()):
        asset.width, asset.height = (900, 1600) if n % 6 < 2 else (1600, 900)
    chosen = [shot["asset_id"] for shot in _plan(source)["carriers"]]
    _mark_views(source, chosen)
    cut = _plan(source)
    shots = cut["carriers"]

    assert any(s["asset_id"] not in chosen for s in shots)
    assert any(len(s["slot"]) > 1 for s in shots)
    assert cut["content_seconds"] < sum(s["seconds"] for s in shots)
    resolved = timing.resolve(shots, source.assets, cut["content_seconds"])
    assert cut["content_seconds"] <= resolved.content_budget == cut["content_cap_seconds"]


def test_a_story_can_use_time_other_outings_cannot_spend_after_the_views_leave(tmp_path):
    days = [
        Day(MAY[0], "Walk", SEASIDE, moments=12),
        Day(MAY[0] + timedelta(days=12), "Park", (46.0, 6.0, "Town", "Homeland"), moments=15),
    ]
    source = film_source(tmp_path, days, seconds=66, span=MAY, moment_gap=timedelta(minutes=30))
    full = _plan(source)
    chosen = [s["asset_id"] for s in full["carriers"]]
    for key in source.assets:
        person = key == chosen[0] or key.startswith("d001")
        source.annotations[key] += " | people=" + ("one" if person else "none")

    cut = _plan(source)
    added = [s for s in cut["carriers"] if s["asset_id"] not in chosen]
    assert added and all("people=one" in s["line"] for s in added)
    assert len({s["moment"] for s in cut["carriers"]}) == len(cut["carriers"])
    assert cut["duration_realization"]["status"] == "near_target"
    assert cut["content_seconds"] <= cut["content_cap_seconds"]
    assert len(cut["carriers"]) <= len(chosen)


def test_a_moment_whose_view_left_can_return_through_a_different_picture(tmp_path):
    source = film_source(
        tmp_path,
        [Day(MAY[0], "Walk", SEASIDE, moments=15)],
        seconds=40,
        span=MAY,
        pictures=2,
        picture_gap=timedelta(seconds=30),
        moment_gap=timedelta(minutes=30),
    )
    # Each moment has a camera clip and a still. Motion wins the first selection.
    for i, asset in enumerate(source.assets.values()):
        if asset.id.endswith("p0"):
            _camera_clip(asset, i, 3.8)
    chosen = [s["asset_id"] for s in _plan(source)["carriers"]]
    spares = {key.replace("p0", "p1") for key in chosen[1:-1]}
    for key in source.assets:
        people = key in spares or key in (chosen[0], chosen[-1])
        source.annotations[key] += " | people=" + ("one" if people else "none")

    cut = _plan(source)
    shots = cut["carriers"]
    added = [s for s in shots if s["asset_id"] not in chosen]
    dropped = [s for s in cut["cut_carriers"] if s.get("review_stage") == "views"]
    assert added and {s["asset_id"] for s in added} <= spares
    assert {s["moment"] for s in added} <= {s["moment"] for s in dropped}
    assert len({s["moment"] for s in shots}) == len(shots)
    assert cut["duration_realization"]["status"] == "near_target"


def test_a_person_film_cannot_give_one_day_the_other_days_turns(tmp_path):
    days = [
        Day(
            MAY[0] + timedelta(days=n * 4),
            f"Day {n}",
            (46.0 + n, 6.0, f"Town {n}", "Homeland"),
            moments=10 if n == 3 else 2,
        )
        for n in range(7)
    ]
    source = film_source(
        tmp_path,
        days,
        seconds=75,
        span=MAY,
        product="person_spotlight",
        moment_gap=timedelta(minutes=30),
    )
    chosen = [s["asset_id"] for s in _plan(source)["carriers"]]
    for key in source.assets:
        people = key.startswith("d003") or key in (chosen[0], chosen[-1])
        source.annotations[key] += " | people=" + ("one" if people else "none")

    cut = _plan(source)
    shown = [s["asset_id"] for s in cut["carriers"]]
    assert set(shown) < set(chosen)
    assert sum(key.startswith("d003") for key in shown) == 2
    assert cut["duration_realization"]["status"] == "editorial_shortfall"
