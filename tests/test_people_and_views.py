"""Who opens and closes the film when the selection has people and views."""

from tests.test_waiting_moments import _outings, _plan


def test_the_film_opens_and_closes_with_people_and_keeps_a_starred_view(tmp_path):
    source = _outings(tmp_path, 9, starred=(0,))
    for key in source.assets:
        label = "one" if int(key[1:4]) in (1, 7) else "none"
        source.annotations[key] += f" | people={label}"
    cut = _plan(source)["carriers"]
    days = [int(c["asset_id"][1:4]) for c in cut]
    assert days[0] == 1
    assert days[-1] == 7
    assert 0 in days[1:-1]
    assert 1 <= len(days[1:-1]) <= 3
    assert len(set(days)) == len(days)
    assert days[1:-1] == sorted(days[1:-1])


def test_use_another_view_of_the_moment_when_the_only_people_were_not_picked(tmp_path):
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
    assert cut[0]["asset_id"] not in chosen
    assert cut[-1]["asset_id"] not in chosen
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
    assert mixed[0]["asset_id"] == person
    assert len(mixed) == 4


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
        return {"asset_id": key, "line": f"people={people}", "slot": list(slot)}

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
    assert "people=one" in cut[0]["line"]
    assert "people=one" in cut[-1]["line"]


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


def test_a_shared_pair_counts_as_two_views_again_when_the_shorter_cut_splits_it(tmp_path):
    from immich_memories.analysis.structure.people_and_views import limit_views

    run, source = _with_a_portrait_pair(tmp_path)
    # The last two views are the best. Initially they share the sixth screen.
    ids = list(source.assets)
    assert run.screen.pages(run.carriers) == 6
    limit_views(run, source, ids.index, era_of=None)
    assert [row["asset_id"] for row in run.carriers] == [ids[0], *ids[-3:]]
    assert run.screen.pages(run.carriers) == 4
    assert run.screen_seconds() <= run.final_content_cap


def test_the_trim_keeps_the_shared_page_if_split_views_would_overrun_the_film(tmp_path):
    from immich_memories.analysis.structure.people_and_views import limit_views

    run, source = _with_a_portrait_pair(tmp_path)
    ids = list(source.assets)
    for row in run.carriers[-2:]:
        row["seconds"] = 16.0
    before = run.screen_seconds()
    budget = source.render_timing.resolve(run.carriers, source.assets, before).content_budget
    assert before <= budget
    limit_views(run, source, ids.index, era_of=None)
    assert [row["asset_id"] for row in run.carriers] == ids
    assert not run.cut_carriers
