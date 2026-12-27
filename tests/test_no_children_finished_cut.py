"""A finished cut is checked for children by their recognised faces, not only its captions."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.reading.people_identities import adapt_editorial_people
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.api.models import Person
from immich_memories.people.context import PersonPromptContext
from tests.editorial_film_fixtures import film_source, home_days


def _known(person_id: str, role: str, born: str) -> PersonPromptContext:
    return PersonPromptContext(
        person_ids=(person_id,),
        name="Cy Example",
        role=role,
        tier=None,
        birth_date=born,
        relationship=role,
        relationship_source="confirmed",
        first_month=None,
        onset=None,
        relationship_current=True,
    )


@pytest.mark.parametrize(("born", "shown"), [("2018-04-02", True), ("1985-04-02", False)])
def test_a_child_no_caption_mentions_breaks_a_no_children_rule_in_the_cut(
    tmp_path, born: str, shown: bool
) -> None:
    days = [replace(day, starred=True) for day in home_days(date(2024, 3, 2), 4, activity="Swim")]
    source = film_source(
        tmp_path,
        days,
        seconds=40,
        span=(date(2024, 1, 1), date(2024, 12, 31)),
        pictures=2,
    )
    for asset in source.assets.values():
        asset.people = [Person(id="person-cy", name="")]
    source = replace(
        source,
        people=adapt_editorial_people({"person-cy": _known("person-cy", "son", born)}),
        intent=replace(source.intent, excluded=("children",)),
    )

    # WHY: no model is asked; the rules read the days as the shipped planner would.
    plan = plan_structure(
        source,
        StructurePlannerPorts(
            judge=NoModelJudge(),
            thumbnail_hash=lambda _asset: None,
            rules=RuleStructureReader(source),
        ),
    ).plan

    codes = {violation["code"] for violation in plan["intent_report"]["violations"]}
    assert plan["carriers"]
    assert ("excluded_subject_shown" in codes) is shown
