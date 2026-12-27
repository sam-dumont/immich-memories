"""A film that promises every year a shot keeps it through its last two swaps.

The final duplicate review refills a slot and the family seat takes one, both after the draft gave
each year its voice. Neither may leave a year with no shot when it had one.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import numpy as np
import pytest

from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.selection.final_hash_review import Voices
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure.finishing import (
    PlanRun,
    final_duplicate_review,
    seat_again_after_review,
)
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.processing.editorial_timing import build_editorial_timing_policy
from tests.editorial_film_fixtures import SEASIDE, Day, film_source
from tests.test_editorial_depth_fill import _apart

EVE, NEW_YEAR = date(2028, 12, 31), date(2029, 1, 1)
PARTNER = "Partner (partner; inner circle)"


def _busy(*years: int, moments: int = 6) -> list[Day]:
    return [Day(date(y, 6, 5), "Home day", moments=moments, starred=True) for y in years]


def _person_film(tmp_path, days, *, seconds=45, pictures=1, product="person_spotlight"):
    days = sorted(days, key=lambda d: d.day)
    source = film_source(
        tmp_path,
        days,
        seconds=seconds,
        span=(date(2026, 1, 1), date(2030, 12, 31)),
        product=product,
        pictures=pictures,
    )
    return replace(
        source,
        render_timing=build_editorial_timing_policy(
            config=source.config,
            target_seconds=seconds,
            memory_type=product,
            transition="crossfade",
        ),
    )


def _plan(source, *, one_scene=()):
    """The no-model draft; the pictures of the `one_scene` days are takes of one scene."""
    assets = list(source.assets)
    prints = np.eye(len(assets) + 1)

    def scene_print(asset):
        same = source.assets[asset].file_created_at.date() in one_scene
        return prints[-1 if same else assets.index(asset)]

    return plan_structure(
        source,
        StructurePlannerPorts(
            judge=NoModelJudge(),
            thumbnail_hash=_apart,
            rules=RuleStructureReader(source),
            scene_print=scene_print,
        ),
    ).plan


def _of_year(plan, year):
    return [c["taken"][:10] for c in plan["carriers"] if c["taken"].startswith(str(year))]


def _across_new_year(tmp_path, *later: Day, product="person_spotlight"):
    """31 December and 1 January are one scene, on either side of the year's edge."""
    days = [
        *_busy(2026, 2027, 2028, 2030),
        Day(EVE, "Eve", starred=True),
        Day(NEW_YEAR, "New year", starred=True),
        *later,
    ]
    return _plan(_person_film(tmp_path, days, product=product), one_scene=(EVE, NEW_YEAR))


def _swapped_in(plan) -> list[str]:
    taken = {c["asset_id"]: c["taken"][:10] for c in plan["carriers"]}
    removals = plan["final_duplicate_review"]["removals"]
    return [taken[row["replacement"]] for row in removals if row.get("replacement") in taken]


def test_a_repeat_that_is_a_years_only_shot_stays_when_the_year_has_nothing_else(tmp_path):
    plan = _across_new_year(tmp_path)

    assert _of_year(plan, 2029) == ["2029-01-01"]
    assert plan["final_duplicate_review"]["kept_only_shots"]


def test_a_repeat_that_is_a_years_only_shot_gives_way_to_another_picture_of_it(tmp_path):
    plan = _across_new_year(tmp_path, Day(date(2029, 1, 2), "Snow"))

    assert _of_year(plan, 2029) == _swapped_in(plan) == ["2029-01-02"]


@pytest.mark.parametrize("product", ["person_spotlight", "trip"])
def test_a_repeat_no_promised_year_depends_on_is_refilled_in_funding_order(tmp_path, product):
    """2029 has another shot, or the film promises no year: any year may take the slot."""
    snow = Day(date(2029, 1, 20), "Snow", moments=3, starred=True)

    plan = _across_new_year(tmp_path, snow, product=product)

    [swapped] = _swapped_in(plan)
    assert not swapped.startswith("2029")


def test_a_family_seat_never_takes_a_years_only_shot(tmp_path):
    """A trip over New Year holds 2029's only shot, the one shot of the film nobody starred."""
    trip = [
        Day(date(2028, 12, 29), "By the sea", SEASIDE, starred=True),
        Day(date(2028, 12, 30), "By the sea", SEASIDE, starred=True),
        Day(EVE, "By the sea", SEASIDE, starred=True),
        Day(NEW_YEAR, "By the sea", SEASIDE),
    ]
    source = _person_film(tmp_path, [*_busy(2026, 2027, 2030, moments=4), *trip], pictures=3)
    for asset_id, asset in source.assets.items():
        if asset.file_created_at.month == 6 and not asset_id.endswith("p0"):
            line = source.annotations[asset_id]
            source.annotations[asset_id] = line.replace(
                " | activity=", f" | with {PARTNER} | activity="
            )
            asset.is_favorite = False

    assert _of_year(_plan(source), 2029) == ["2029-01-01"]


# ── a replacement the settled length can't hold ──────────────────────────


def _shot(asset, taken, seconds=3.5, **more):
    return {
        "asset_id": asset,
        "taken": taken,
        "kind": "still",
        "seconds": seconds,
        "story_episode": "S1",
        "favourite": False,
        **more,
    }


OLDER = _shot("older", "2028-12-31T10:00:00+00:00")
ONLY = _shot("only", "2029-01-01T10:00:00+00:00")
OTHER_YEAR = _shot("other-year", "2027-06-05T10:00:00+00:00")
SPOKEN = _shot("spoken", "2029-01-05T10:00:00+00:00", 7.0, speech_regions=[(0.5, 7.0)])
# WHY: motion is measured on real clips; these shots have none.
PORTS = SimpleNamespace(
    resolve_motion=None,
    thumbnail_hash={
        "older": "0" * 16,
        "only": "0" * 16,
        "spoken": "f" * 16,
        "other-year": "a" * 16,
    }.get,
    scene_print=None,
)


def _year(taken: str) -> str:
    return taken[:4]


def _reviewed(final_content_cap: float) -> PlanRun:
    """2029's only shot repeats one of 2028; funding order offers another year's picture first."""
    run = PlanRun(carriers=[dict(OLDER), dict(ONLY)], final_content_cap=final_content_cap)
    final_duplicate_review(
        run,
        PORTS,
        prior=None,
        prior_assets=set(),
        replacements_for=lambda _c: [("elsewhere", dict(OTHER_YEAR)), ("elsewhere", dict(SPOKEN))],
        voices=Voices(_year, lambda _c: [("elsewhere", dict(SPOKEN))]),
        admits=lambda _row, _cut: True,
    )
    return run


def test_a_years_only_shot_is_refilled_from_its_own_year():
    assert [c["asset_id"] for c in _reviewed(20.0).carriers] == ["older", "spoken"]


def test_a_refill_the_film_cannot_hold_gives_the_year_its_repeat_back():
    run = _reviewed(7.0)

    assert [c["asset_id"] for c in run.carriers] == ["older", "only"]
    assert [c["asset_id"] for c in run.cut_carriers] == ["spoken"]
    assert run.final_duplicates["removals"] == []


def test_a_seat_the_film_cannot_hold_gives_the_year_its_shot_back():
    run = PlanRun(carriers=[dict(OLDER), dict(ONLY)], final_content_cap=7.0)

    seat_again_after_review(
        run, PORTS, seat=lambda cut: [cut[0], dict(SPOKEN) | {"family_seat": True}], era_of=_year
    )

    assert [c["asset_id"] for c in run.carriers] == ["older", "only"]
    assert [c["asset_id"] for c in run.cut_carriers] == ["spoken"]
