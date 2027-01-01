"""Who opens and closes the film when the selection has people and views."""

import pytest

from tests.test_waiting_moments import _outings, _plan


def test_a_starred_view_keeps_its_day_even_when_it_is_the_only_opening(tmp_path):
    source = _outings(tmp_path, 9, starred=(0,))
    for key in source.assets:
        label = "one" if int(key[1:4]) in (1, 7) else "none"
        source.annotations[key] += f" | people={label}"
    cut = _plan(source)["carriers"]
    days = [int(c["asset_id"][1:4]) for c in cut]
    assert days[:2] == [0, 1]
    assert days == list(range(9))
    assert days == sorted(set(days))


def test_unused_people_cannot_displace_the_selected_days(tmp_path):
    from datetime import date

    from tests.editorial_film_fixtures import Day, film_source
    from tests.test_waiting_moments import MAY

    days = [
        Day(date(2030, 5, 3 * n), f"Day {n}", (46.0 + n, 5.0, f"Town {n}", "Homeland"))
        for n in range(1, 8)
    ]
    source = film_source(tmp_path, days, seconds=38, span=MAY, pictures=2)
    original = _plan(source)["carriers"]
    chosen = {row["asset_id"] for row in original}
    assert len(chosen) >= 3
    for key in source.assets:
        source.annotations[key] += " | people=" + ("none" if key in chosen else "two")
    cut = _plan(source)["carriers"]
    assert {row["taken"][:10] for row in cut} == {row["taken"][:10] for row in original}
    assert len({c["asset_id"] for c in cut}) == len(cut)


def test_lone_person_does_not_repeat_and_a_landscape_needs_no_person(tmp_path):
    source = _outings(tmp_path, 8)
    for key in source.assets:
        source.annotations[key] += " | people=none"
    landscape = _plan(source)["carriers"]
    assert len(landscape) > 4
    person = landscape[2]["asset_id"]
    source.annotations[person] = source.annotations[person].replace("people=none", "people=one")
    mixed = _plan(source)["carriers"]
    assert [r["asset_id"] for r in mixed].count(person) == 1
    assert [row["asset_id"] for row in mixed] == [row["asset_id"] for row in landscape]


def test_a_performance_without_detectable_faces_keeps_its_shots(tmp_path):
    source = _outings(tmp_path, 8)
    for key in source.assets:
        source.annotations[key] = (
            source.annotations[key].replace("activity=playing", "activity=performing")
            + " | people=none"
        )
    assert len(_plan(source)["carriers"]) > 4


def test_shared_screens_move_whole_and_have_one_place_in_the_film():
    from immich_memories.analysis.structure.people_and_views import play_order

    def shot(key, people, slot):
        return {
            "asset_id": key,
            "line": f"people={people}",
            "slot": list(slot),
            "taken": "2030-04-01",
        }

    cut = [
        shot("a", "none", "a"),
        shot("b", "one", "bc"),
        shot("c", "none", "bc"),
        shot("d", "two", "d"),
        shot("e", "none", "e"),
    ]
    assert "".join(r["asset_id"] for r in play_order(cut)) == "bcaed"


def test_an_unnamed_face_cannot_overrule_an_empty_frame(tmp_path):
    from immich_memories.api.models import Person

    source = _outings(tmp_path, 6)
    for key, asset in source.assets.items():
        seen = int(key[1:4]) in (1, 4)
        source.annotations[key] += " | people=" + ("one" if seen else "none")
        asset.people = [Person(id=f"unidentified-{key}")]
    plan = _plan(source)
    cut = plan["carriers"]
    assert len(cut) == 6
    assert not any(row.get("known_people") for row in cut)


def _with_a_portrait_pair(tmp_path):
    from dataclasses import replace
    from datetime import timedelta

    from immich_memories.analysis.selection.screen_time import ScreenTime
    from immich_memories.analysis.structure.finishing import PlanRun
    from immich_memories.processing.editorial_timing import build_editorial_timing_policy
    from tests.editorial_film_fixtures import Day, film_source
    from tests.test_editorial_shared_slot_selection import LANDSCAPE, MAY

    source = film_source(
        tmp_path,
        [Day(MAY[0], "Walk", moments=7)],
        seconds=45,
        span=MAY,
        moment_gap=timedelta(minutes=1),
    )
    timing = build_editorial_timing_policy(
        config=source.config, target_seconds=45, memory_type="monthly_highlights"
    )
    source = replace(source, render_timing=timing)
    run = PlanRun(screen=ScreenTime(LANDSCAPE, source.assets))
    for n, asset in enumerate(source.assets.values()):
        asset.width, asset.height = (900, 1600) if n >= 5 else (1600, 900)
        run.carriers.append(
            {
                "asset_id": asset.id,
                "taken": asset.file_created_at.isoformat(),
                "kind": "still",
                "line": "people=none" if n else "people=one",
                "seconds": 3.0,
            }
        )
    return run, source


def test_framing_keeps_the_shared_pair_and_duration(tmp_path):
    from immich_memories.analysis.structure.people_and_views import mark_known_people

    run, source = _with_a_portrait_pair(tmp_path)
    before = run.screen_seconds()
    ids = list(source.assets)
    assert run.screen.pages(run.carriers) == 6
    for row in run.carriers:
        mark_known_people(row, source)
    assert [row["asset_id"] for row in run.carriers] == ids
    assert run.screen.pages(run.carriers) == 6
    assert run.screen_seconds() == before


def test_the_end_page_stays_whole_even_when_its_views_are_long(tmp_path):
    from immich_memories.analysis.structure.people_and_views import mark_known_people

    run, source = _with_a_portrait_pair(tmp_path)
    ids = list(source.assets)
    for row in run.carriers[-2:]:
        row["seconds"] = 16.0
    before = run.screen_seconds()
    budget = source.render_timing.resolve(run.carriers, source.assets, before).content_budget
    assert before <= budget
    for row in run.carriers:
        mark_known_people(row, source)
    assert [row["asset_id"] for row in run.carriers] == ids
    assert not run.cut_carriers


def test_a_trip_cannot_borrow_its_opening_or_closing_from_a_different_day(tmp_path):
    source = _outings(tmp_path, 7)
    for key in source.assets:
        label = "one" if int(key[1:4]) in (1, 5) else "none"
        source.annotations[key] += f" | people={label}"
    cut = _plan(source)["carriers"]
    days = [int(c["asset_id"][1:4]) for c in cut]
    assert days == list(range(7))


def test_an_upright_pair_cannot_cross_midnight_to_open_a_film():
    from immich_memories.analysis.structure.people_and_views import play_order

    def shot(key, label, day, slot):
        return {
            "asset_id": key,
            "line": f"people={label}",
            "taken": f"2030-04-0{day}",
            "slot": list(slot),
        }

    rows = [
        shot("a", "none", 1, "a"),
        shot("b", "one", 2, "bc"),
        shot("c", "none", 2, "bc"),
        shot("d", "two", 3, "d"),
        shot("e", "none", 4, "e"),
    ]
    assert play_order(rows) == rows


def test_an_unknown_date_is_not_permission_to_move_a_shared_screen():
    from immich_memories.analysis.structure.people_and_views import play_order

    rows = [
        {"asset_id": "view", "line": "people=none"},
        {"asset_id": "group", "line": "people=two"},
    ]
    assert play_order(rows) == rows


def test_a_named_person_in_a_wide_view_needs_a_visible_face_to_close(tmp_path):
    from immich_memories.analysis.facts.clearest_face import face_view
    from immich_memories.analysis.facts.subject_framing import FaceBox
    from immich_memories.analysis.structure.people_and_views import mark_known_people, play_order
    from immich_memories.api.models import Person
    from tests.test_extra_pictures import heads

    run, source = _with_a_portrait_pair(tmp_path)
    run.carriers = run.carriers[:3]
    first, portrait, wide = run.carriers
    portrait["line"] = "people=two"
    wide.update(line="people=one", favourite=True, kind="video")
    key = wide["asset_id"]
    source.assets[key].people = [Person(id="known", name="Someone")]
    heads(source, key, frame_kind="place_or_scenery", people="one")

    def read_at(size):
        box = FaceBox(0.3, 0.3, 0.3 + size, 0.3 + size, named=True)
        return lambda _: face_view([box], [1.0])

    mark_known_people(wide, source, face_view=read_at(0.2))
    assert play_order(run.carriers) == [first, portrait, wide]
    mark_known_people(wide, source, face_view=read_at(0.03))
    assert play_order(run.carriers) == [first, wide, portrait]


def test_a_subject_on_the_last_day_cannot_cost_a_trip_its_other_days(tmp_path):
    from dataclasses import replace
    from datetime import date

    from immich_memories.processing.editorial_timing import build_editorial_timing_policy
    from tests.editorial_film_fixtures import Day, film_source
    from tests.test_waiting_moments import MAY

    days = [
        Day(
            date(2030, 5, 1 + 2 * n),
            f"Day {n}",
            (46.0 + n, 5.0, f"Town {n}", "Homeland"),
            moments=4,
        )
        for n in range(12)
    ]
    source = film_source(tmp_path, days, seconds=90, span=MAY)
    timing = build_editorial_timing_policy(
        config=source.config, target_seconds=90, memory_type=source.case.product
    )
    source = replace(source, render_timing=timing)
    for key in source.assets:
        source.annotations[key] += " | people=" + ("one" if int(key[1:4]) == 11 else "none")
    cut = _plan(source)
    assert len({r["taken"][:10] for r in cut["carriers"]}) == 12
    assert cut["content_seconds"] >= 80


def test_an_animal_can_open_a_film_without_a_human_face():
    from immich_memories.analysis.structure.people_and_views import play_order

    view = {"asset_id": "view", "line": "people=none", "taken": "2030-01-02"}
    for line in ("animals=dog", "activity=animal-nature", "A brown dog runs along the sand."):
        animal = dict(view, asset_id="animal", line=f"{line} | people=none")
        assert play_order([view, animal]) == [animal, view]


@pytest.mark.parametrize(("minutes", "order"), [(8, [0, 1, 2]), (4, [1, 0, 2])])
def test_an_opening_moves_only_if_the_new_joins_preserve_the_length(tmp_path, minutes, order):
    from dataclasses import replace
    from datetime import timedelta

    from immich_memories.processing.editorial_timing import build_editorial_timing_policy
    from tests.editorial_film_fixtures import Day, film_source
    from tests.test_waiting_moments import MAY

    source = film_source(
        tmp_path,
        [Day(MAY[0], "Walk", moments=3, starred=True)],
        seconds=45,
        span=MAY,
        moment_gap=timedelta(minutes=minutes),
    )
    timing = build_editorial_timing_policy(
        config=source.config, target_seconds=45, memory_type=source.case.product, transition="smart"
    )
    for n, key in enumerate(source.assets):
        source.annotations[key] += " | people=" + ("one" if n == 1 else "none")
    # Opening on the middle shot puts the views together. Sixteen minutes
    # apart earns them a fade that shortens the film. Eight minutes does not.
    cut = _plan(replace(source, render_timing=timing))["carriers"]
    keys = list(source.assets)
    assert [r["asset_id"] for r in cut] == [keys[n] for n in order]
