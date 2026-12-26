"""An event's film shows the busy minutes its length was counted on."""

import hashlib
from collections import Counter
from datetime import date, timedelta

import pytest

from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure.planner import plan_structure
from tests.editorial_film_fixtures import SEASIDE, Day, film_source
from tests.test_event_duration import LOOKS

SPELLS = 5


def _shots_per_spell(tmp_path, *, looks, product="special_day", days=1, seconds=100.0):
    """Five spells an hour apart, each four pictures within two minutes, one of them starred."""
    dates = [date(2030, 7, 6) + timedelta(days=n) for n in range(days)]
    captured = film_source(
        tmp_path,
        [Day(day, "A race by the road", SEASIDE, moments=SPELLS) for day in dates],
        seconds=seconds * days,
        span=(dates[0], dates[-1]),
        product=product,
        home_base=False,
        pictures=4,
        picture_gap=timedelta(seconds=40),
        moment_gap=timedelta(hours=1),
    )
    for n, asset_id in enumerate(sorted(captured.assets)):
        captured.assets[asset_id].is_favorite = asset_id.endswith("p0")
        captured.assets[asset_id].thumbhash = looks[n % len(looks)]
    plan = plan_structure(
        captured,
        StructurePlannerPorts(
            judge=NoModelJudge(),
            thumbnail_hash=lambda a: hashlib.sha256(a.encode()).hexdigest()[:16],
            rules=RuleStructureReader(captured),
        ),
    ).plan
    return sorted(Counter(c["moment"] for c in plan["carriers"]).values())


@pytest.mark.parametrize("product", ["special_day", "album"])
def test_pictures_that_look_different_are_shots_of_their_own(tmp_path, product):
    assert _shots_per_spell(tmp_path, looks=LOOKS, product=product) == [4] * SPELLS


def test_an_event_fills_the_length_its_shots_were_counted_for(tmp_path):
    """Twenty shots at 3.5 s and the titles are 75 s: the fill does not stop at 85 in 100."""
    assert sum(_shots_per_spell(tmp_path, looks=LOOKS, seconds=75.0)) >= 19


@pytest.mark.parametrize("looks", [LOOKS[:1], [None]])
def test_pictures_that_look_the_same_stay_one_shot(tmp_path, looks):
    assert _shots_per_spell(tmp_path, looks=looks) == [1] * SPELLS


@pytest.mark.parametrize(
    ("product", "days"), [("trip", 1), ("monthly_highlights", 1), ("album", 3)]
)
def test_any_other_film_spaces_its_shots_as_before(tmp_path, product, days):
    seen = _shots_per_spell(tmp_path / "a", looks=LOOKS, product=product, days=days)

    assert seen == _shots_per_spell(tmp_path / "b", looks=[None], product=product, days=days)
