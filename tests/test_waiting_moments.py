"""A moment left out for the SOFT mark alone joins a film that has room, and touches no other shot.

Offered with the others, those moments moved picks among pictures that never had a mark: a real
month lost its only video that way, and no marked picture had come in.
"""

from __future__ import annotations

import random
from datetime import date

import pytest

from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.preparation.subject_sharpness import (
    FACE_BLURRED,
    FACE_SHARP,
    IN_MOTION,
    NO_FACE,
    NOT_MEASURED,
)
from immich_memories.analysis.reading.annotation_lines import AssetAnnotationLine
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.stories.slots import weight_caps
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.api.models import Person
from tests.editorial_film_fixtures import SEASIDE, Day, film_source, home_days
from tests.test_editorial_depth_fill import _apart
from tests.test_editorial_story_time import generated_month
from tests.test_thin_automatic_films import _cut, _reach_the_cut

MAY = (date(2030, 5, 1), date(2030, 5, 31))
SOFT = " | SOFT (blurry)"


def _plan(source, reading=None, **ports):
    ports = StructurePlannerPorts(
        judge=NoModelJudge(),
        thumbnail_hash=_apart,
        rules=RuleStructureReader(source),
        subject_reading=reading,
        **ports,
    )
    return plan_structure(source, ports).plan


def _outings(tmp_path, count, *, marked=(), starred=(), moments=1, seconds=60):
    """Separate days away, one story each; the ``marked`` ones hold only soft pictures."""
    days = [
        Day(date(2030, 5, 1 + 3 * n), f"Outing {n}", (46.0 + n, 5.0, f"Town {n}", "Homeland"))
        for n in range(count)
    ]
    source = film_source(tmp_path, days, seconds=seconds, span=MAY)
    for asset in source.assets.values():
        if int(asset.id[1:4]) in marked:
            source.annotations[asset.id] += SOFT
        asset.is_favorite = int(asset.id[1:4]) in starred
    return source


def _shots(plan):
    return [(shot["asset_id"], shot["seconds"]) for shot in plan["carriers"]]


def _days(plan):
    return {int(shot["asset_id"][1:4]) for shot in plan["carriers"]}


def test_a_short_film_shows_the_moment_it_had_left_out(tmp_path):
    before = _plan(_outings(tmp_path / "before", 4, marked={2}))
    after = _plan(_outings(tmp_path / "after", 4, marked={2}), lambda _asset: FACE_SHARP)

    assert _days(before) == {0, 1, 3}
    assert _days(after) == {0, 1, 2, 3}
    assert [shot for shot in _shots(after) if shot[0] != "d002-m0-p0"] == _shots(before)
    assert [shot["taken"] for shot in after["carriers"]] == sorted(
        shot["taken"] for shot in after["carriers"]
    )
    assert before["softness"] == {}
    assert after["softness"] == {
        "d002-m0-p0": {"soft": True, "overruled": True, "why": "face sharp", "seated": True}
    }


@pytest.mark.parametrize(
    ("reading", "shown"),
    [
        (FACE_SHARP, True),
        (IN_MOTION, True),
        # A cat, a child asleep, a hug from behind: the moment has nothing else to show.
        (NO_FACE, True),
        (FACE_BLURRED, False),
        (NOT_MEASURED, False),
    ],
)
def test_the_subject_decides_whether_the_moment_comes_in(tmp_path, reading, shown):
    plan = _plan(_outings(tmp_path, 4, marked={2}), lambda _asset: reading)

    assert (2 in _days(plan)) is shown
    assert plan["softness"]["d002-m0-p0"]["why"] == reading


def test_a_blurred_close_up_of_a_thing_stays_out(tmp_path):
    source = _outings(tmp_path, 4, marked={2}, starred={0, 1, 3})
    [panel] = [asset for asset in source.assets if asset.startswith("d002")]
    caption = "A white and red box with black text on it."
    source.audience_annotations[panel] = AssetAnnotationLine(
        panel,
        source.annotations[panel],
        description=caption,
        heads=(("people", "one"), ("activity", "working"), ("frame_kind", "people_moment")),
    )
    source.annotations[panel] = f"2030-05-07 09:00 | {caption} | activity=working{SOFT}"
    # Immich reads this library's faces: it found one elsewhere, and none here.
    other = source.assets["d000-m0-p0"]
    source.assets["d000-m0-p0"] = other.model_copy(
        update={"people": [Person(id="person-robin", name="Robin")]}
    )

    assert 2 not in _days(_plan(source, lambda _asset: NO_FACE))


def _refined(source, reading):
    """The film as a model tier makes it: a draft, then the film refined from its shots."""
    drafts = []

    def refine(captured, draft):
        drafts.append([shot["asset_id"] for shot in draft.carriers])
        return captured, StructurePlannerPorts(
            judge=NoModelJudge(),
            thumbnail_hash=_apart,
            rules=RuleStructureReader(captured),
            subject_reading=reading,
            draft=draft,
        )

    return _plan(source, reading, refine=refine), drafts


@pytest.mark.parametrize("reading", [FACE_SHARP, IN_MOTION, NO_FACE])
def test_a_period_of_nothing_but_marked_pictures_is_a_film(tmp_path, reading):
    """The draft had no shot, so the film ended before anything looked at its waiting moments."""
    plan, drafts = _refined(_outings(tmp_path, 1, marked={0}), lambda _asset: reading)

    assert drafts == [["d000-m0-p0"]]
    assert _days(plan) == {0}


def test_a_period_of_nothing_but_blurred_faces_is_no_film(tmp_path):
    plan, drafts = _refined(_outings(tmp_path, 2, marked={0, 1}), lambda _asset: FACE_BLURRED)

    assert plan["carriers"] == drafts == []


def test_a_draft_with_shots_leaves_its_waiting_moments_to_the_film(tmp_path):
    plan, drafts = _refined(_outings(tmp_path, 4, marked={2}), lambda _asset: FACE_SHARP)

    assert drafts == [["d000-m0-p0", "d001-m0-p0", "d003-m0-p0"]]
    assert _days(plan) == {0, 1, 2, 3}


def test_automation_still_declines_the_film_when_it_comes_out_too_thin(tmp_path):
    plan, _drafts = _refined(_outings(tmp_path, 1, marked={0}), lambda _asset: FACE_SHARP)
    cut = _cut(plan["duration_realization"]["selected_content_seconds"], shots=1)

    assert "rendering" not in _reach_the_cut(cut, "--decline-thin-film")
    assert "rendering" in _reach_the_cut(cut)  # a person who asks for it gets it


def test_a_film_with_no_room_asks_nothing(tmp_path):
    asked = []

    def reading(asset):
        asked.append(asset.id)
        return FACE_SHARP

    before = _plan(_outings(tmp_path / "before", 10, marked={4}, seconds=30))
    after = _plan(_outings(tmp_path / "after", 10, marked={4}, seconds=30), reading)

    assert before["duration_realization"]["status"] == "near_target"
    assert _shots(after) == _shots(before)
    assert not asked


def _marked_month(tmp_path, seed, *, sparse):
    """A generated month, or five days at most of one, a fifth of its pictures marked soft."""
    month = generated_month(seed)
    days = month.days[: 1 + seed % 5] if sparse else month.days
    source = film_source(
        tmp_path, days, seconds=month.seconds, span=(date(2030, 7, 1), date(2030, 7, 31))
    )
    dice = random.Random(seed)  # noqa: S311
    for asset in source.assets:
        source.annotations[asset] += SOFT if dice.random() < 0.2 else ""
    return source


@pytest.mark.parametrize("sparse", [False, True], ids=["month", "few-days"])
@pytest.mark.parametrize("seed", range(20))
def test_every_shot_of_the_film_stays_as_it_was(tmp_path, seed, sparse):
    before = _plan(_marked_month(tmp_path / "before", seed, sparse=sparse))
    after = _plan(_marked_month(tmp_path / "after", seed, sparse=sparse), lambda _a: FACE_SHARP)

    added = {a for a, read in after["softness"].items() if read.get("seated")}
    assert [shot for shot in _shots(after) if shot[0] not in added] == _shots(before)
    if before["duration_realization"]["status"] == "near_target":
        assert not added


def test_a_story_takes_no_more_shots_than_its_weight_grants(tmp_path):
    days = [Day(date(2030, 5, 3), "At sea", SEASIDE, moments=8), *home_days(date(2030, 5, 9), 1)]
    source = film_source(tmp_path, days, seconds=120, span=MAY)
    for asset in list(source.assets)[1:8]:
        source.annotations[asset] += SOFT

    plan = _plan(source, lambda _asset: FACE_SHARP)

    sea = [shot for shot in plan["carriers"] if shot["asset_id"].startswith("d000")]
    assert sea[0]["story_weight"] == "minor"
    assert len(sea) == weight_caps(plan["slots_total"])["minor"] == 2
