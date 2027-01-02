"""Extra pictures: what may stand beside a finished film's shots, and everything that may not.

A real no-model selection over a generated library. Each rule is asked about one picture the
film left out and would otherwise use, so a refusal can only come from what the test changed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from itertools import chain, combinations

import numpy as np
import pytest
import sqlalchemy as sa

from immich_memories.analysis.audience.shareability import FlagRow
from immich_memories.analysis.audience.verdicts import AudienceBank
from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.film.intent import build_editorial_intent
from immich_memories.analysis.film.material import build_material, read_wall
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure import extra_pictures
from immich_memories.analysis.structure.extra_picture_rules import REFUSALS
from immich_memories.analysis.structure.extra_pictures import (
    GROUP_MATERIAL,
    group_material,
)
from immich_memories.analysis.structure.group_material import THEMES, GroupMaterial
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.api.models import ExifInfo, Person
from immich_memories.api.person_expression import PersonExpression
from immich_memories.config.loader import Config
from immich_memories.db.tables import head_facts
from immich_memories.processing.face_run import FACE_RUN
from immich_memories.processing.group_grids import ONE_PERSON
from immich_memories.processing.shot_layout import FilmScreen
from tests.annotation_rows import add_rows, annotation_store, read_rows
from tests.editorial_film_fixtures import Day, film_source
from tests.test_editorial_depth_fill import _apart

MAY = (date(2030, 5, 1), date(2030, 5, 31))
HEADS = {
    "frame_kind": "people_moment",
    "people": "one",
    "activity": "playing",
    "location": "outdoor",
    "venue": "other",
    "children": "no",
    "screen": "no",
    "uncovered_person": "no",
    "doc_docling": "photograph",
    "nsfw_marqo": "no",
}


def library(tmp_path, *, days=12, pictures=3, seconds=40, product="monthly_highlights"):
    outings = [Day(date(2030, 5, 1) + timedelta(n), f"Outing {n}", moments=2) for n in range(days)]
    source = film_source(
        tmp_path, outings, seconds=seconds, span=MAY, pictures=pictures, product=product
    )
    # The owner starred the first picture of every day, so the no-model reader has a film to make.
    for asset_id, asset in source.assets.items():
        asset.is_favorite = asset_id.endswith("-m0-p0")
    store = annotation_store()
    add_rows(store, "head_facts", *(_exposure(asset_id, 0.01) for asset_id in source.assets))
    return replace(
        source,
        store=store,
        extra_pictures=(),
        looks_for=frozenset({FACE_RUN, ONE_PERSON}),
        # As every real run has one: selection then names each shot's screen on its row.
        film_screen=FilmScreen((1920, 1080), "blur"),
        pixel_facts=dict.fromkeys(source.assets, (100.0, 118.0)),
        annotations=dict(source.annotations),
        shareability_flags={},
        audience_annotations={
            key: replace(row, heads=tuple(HEADS.items()))
            for key, row in source.audience_annotations.items()
        },
    )


def _exposure(asset_id, confidence):
    return {
        "asset_id": asset_id,
        "head": "nsfw_marqo",
        "version": Config(tier="gpu").editorial.active_head_versions["nsfw_marqo"],
        "label": "no",
        "confidence": confidence,
        "encoder_key": "k",
    }


def film(source, **ports):
    """The finished film, and beside it what groups can be made of when the source asks."""
    made = StructurePlannerPorts(
        judge=NoModelJudge(),
        rules=RuleStructureReader(source),
        **{"thumbnail_hash": _apart} | ports,
    )
    result = plan_structure(replace(source, extra_pictures=None), made)
    if source.extra_pictures is not None:
        found = result.look_beside(source.extra_pictures, source.looks_for, lambda _source: made)
        result.plan[GROUP_MATERIAL] = found.as_record()
    return result


def beside(source, cut, bank=None, **ports):
    """The search alone, beside a cut that stays as it is whatever the test changes."""
    return searched(source, cut, bank, **ports).as_record()


def searched(source, cut, bank=None, **ports):
    settled = StructurePlannerPorts(judge=NoModelJudge(), thumbnail_hash=_apart)
    wall = read_wall(source)
    material = build_material(source, settled, wall)
    used = replace(settled, **ports)
    bank = bank or AudienceBank(None, answerer="rules")
    # Selection makes a story of every day of this library.
    story_of = {key: str(asset.local_taken_at.date()) for key, asset in source.assets.items()}
    return group_material(cut, source, used, material, wall, bank, story_of)


def shots(result):
    return [(row["asset_id"], row["seconds"]) for row in result.plan["carriers"]]


def extras(result):
    return result.plan[GROUP_MATERIAL]


def usable(result):
    return [row["asset_id"] for row in extras(result)["extras"]]


def why_not(result, asset_id):
    return next(
        (reason for reason, ids in extras(result)["refused"].items() if asset_id in ids), None
    )


def heads(source, asset_id, **changed):
    row = source.audience_annotations[asset_id]
    source.audience_annotations[asset_id] = replace(
        row, heads=tuple((dict(row.heads) | changed).items())
    )


def caption(source, asset_id, text):
    row = source.audience_annotations[asset_id]
    source.annotations[asset_id] = source.annotations[asset_id].replace(row.description, text)
    source.audience_annotations[asset_id] = replace(row, description=text)


def forget_head(source, asset_id, name):
    row = source.audience_annotations[asset_id]
    source.audience_annotations[asset_id] = replace(
        row, heads=tuple((head, label) for head, label in row.heads if head != name)
    )


def test_each_extra_picture_knows_its_place_in_the_film(tmp_path):
    source = library(tmp_path)

    result = film(source)

    rows = extras(result)["extras"]
    chosen = [asset_id for asset_id, _ in shots(result)]
    assert rows
    assert not set(usable(result)) & set(chosen)
    for row in rows:
        when = source.assets[row["asset_id"]].local_taken_at
        assert row["after"] == sum(source.assets[a].local_taken_at <= when for a in chosen)
        assert row["beside"] in chosen
    moments = {a: alias for alias, ids in source.moment_asset_ids.items() for a in ids}
    assert {row["purpose"] for row in rows} == {"moment", "period"}
    assert all(
        (moments[row["asset_id"]] == moments[row["beside"]]) == (row["purpose"] == "moment")
        for row in rows
    )


def test_looking_for_extra_pictures_changes_nothing_of_the_film(tmp_path):
    source = library(tmp_path)

    plain = film(replace(source, extra_pictures=None))
    asked = film(source)

    assert GROUP_MATERIAL not in plain.plan
    assert {k: v for k, v in asked.plan.items() if k != GROUP_MATERIAL} == plain.plan


def test_every_still_alone_on_its_screen_may_move_into_a_group(tmp_path):
    result = film(library(tmp_path))

    rows = result.plan["carriers"]
    alone = {r["asset_id"] for r in rows if r["slot"] == [r["asset_id"]] and r["kind"] == "still"}
    assert alone
    assert {photo["asset_id"] for photo in extras(result)["photos"]} == alone


def test_a_photo_is_empty_only_when_everything_read_about_it_says_so(tmp_path):
    source = library(tmp_path)
    cut = [dict(row) for row in film(source).plan["carriers"]]
    alone = [row["asset_id"] for row in cut if row["kind"] == "still" and len(row["slot"]) == 1]
    lake, behind, named, unread, faced = alone[:5]
    for asset_id in (lake, behind, named, unread, faced):
        heads(source, asset_id, frame_kind="place_or_scenery", people="none")
        caption(source, asset_id, "A lake below mountains.")
        source.assets[asset_id].people = []
        source.assets[asset_id].faces = []
    # Seen from behind: no face was found, and the caption names them.
    caption(source, behind, "A woman walks towards a lake.")
    source.assets[named].people = [Person(id="person-Robin", name="Robin")]
    forget_head(source, unread, "people")
    heads(source, faced, people="one")

    photos = {row["asset_id"]: row["empty"] for row in beside(source, cut)["photos"]}

    assert {key: photos[key] for key in (lake, behind, named, unread, faced)} == {
        lake: True, behind: False, named: False, unread: False, faced: False,
    }  # fmt: skip


def test_the_same_library_gives_the_same_extra_pictures(tmp_path):
    source = library(tmp_path)

    assert extras(film(source)) == extras(film(source))


def test_every_usable_picture_is_offered_the_best_first(tmp_path):
    source = library(tmp_path)
    cut = film(source).plan["carriers"]
    source.pixel_facts.update({a: (100.0 + n, 118.0) for n, a in enumerate(source.assets)})

    found = beside(source, cut)

    assert not found["refused"] and not found["not_looked_at"]
    assert len(found["extras"]) == len(source.assets) - len(cut)
    order = [(not row["starred"], -row["quality"]) for row in found["extras"]]
    assert order == sorted(order)


@pytest.fixture
def at_most(monkeypatch):
    return lambda looks: monkeypatch.setattr(extra_pictures, "_MOST_LOOKS", looks)


def test_a_period_too_large_to_read_whole_is_read_all_over(tmp_path, at_most):
    source = library(tmp_path)
    at_most(6)

    found = extras(film(source))

    days = {row["taken"][:10] for row in found["extras"]}
    assert len(found["extras"]) == len(days) == 6
    assert min(days) <= "2030-05-04" and max(days) >= "2030-05-09"
    assert len(found["not_looked_at"]) > 6


def test_the_best_picture_of_a_day_goes_first_and_a_star_before_that(tmp_path, at_most):
    source = library(tmp_path)
    cut = film(replace(source, extra_pictures=None)).plan["carriers"]
    of_one_day = [r for r in beside(source, cut)["extras"] if r["taken"].startswith("2030-05-04")]
    sharp, starred = (row["asset_id"] for row in of_one_day[-2:])

    at_most(12)

    def first_of_the_day():
        found = beside(source, cut)["extras"]
        return [r["asset_id"] for r in found if r["taken"].startswith("2030-05-04")]

    source.pixel_facts[sharp] = (900.0, 118.0)
    assert first_of_the_day() == [sharp]
    source.assets[starred].is_favorite = True
    assert first_of_the_day() == [starred]


def _flag(source, asset_id):
    source.shareability_flags[asset_id] = (FlagRow(asset_id, "never_auto", "", "owner"),)


def _burst(tmp_path, count=5):
    source = library(tmp_path, days=1, pictures=count)
    keys = next(iter(source.moment_asset_ids.values()))
    start = source.assets[keys[0]].file_created_at
    for second, key in enumerate(keys):
        source.assets[key].file_created_at = start + timedelta(seconds=second)
        source.assets[key].exif_info = ExifInfo(make="Camera", model="A")
    return source, [{"asset_id": keys[0], "kind": "still", "seconds": 4}], keys


def test_a_burst_keeps_other_views_of_the_scene_without_changing_the_wall_or_cut(tmp_path):
    source, cut, (shot, *others) = _burst(tmp_path)
    found = searched(source, cut, scene_print=_all_alike(source, 0.95, {}))
    assert not found.extras
    assert cut == [{"asset_id": shot, "kind": "still", "seconds": 4}]
    assert [row.asset_id for row in found.bursts[shot]] == others
    saved = GroupMaterial.from_record(found.as_record())
    assert saved.picture(others[0]) == found.bursts[shot][0]


def test_burst_frames_still_pass_the_privacy_and_sharpness_checks(tmp_path):
    source, cut, (shot, private, doc, person, flagged, soft, weak, *others) = _burst(tmp_path, 9)
    heads(source, private, venue="bedroom")
    source.annotations[doc] += " | document=table"
    source.assets[person].people = [Person(id="excluded")]
    source = replace(source, case=replace(source.case, excluded_person_ids=("excluded",)))
    _flag(source, flagged)
    source.annotations[soft] += " | SOFT (blurry)"
    source.annotations[weak] += " | DARK"
    assert [row.asset_id for row in searched(source, cut).bursts[shot]] == [weak, *others]


def test_a_burst_skips_copies_and_other_cameras(tmp_path):
    source, cut, (shot, first, copy, same, other, *rest) = _burst(tmp_path, 7)
    source.assets[other].exif_info.make = "Another"
    copies = {copy: first, same: shot}
    found = beside(source, cut, thumbnail_hash=lambda key: _apart(copies.get(key, key)))
    assert [row["asset_id"] for row in found["bursts"][shot]] == [first, *rest]


def test_two_other_frames_make_no_burst_and_a_record_without_bursts_loads(tmp_path):
    source, cut, keys = _burst(tmp_path, 4)
    source.assets[keys[-1]].file_created_at += timedelta(seconds=3)
    record = beside(source, cut)
    assert "bursts" not in record
    assert GroupMaterial.from_record(record).as_record() == record


def test_a_long_burst_spreads_five_frames_between_the_ends(tmp_path):
    source, cut, (*others, shot) = _burst(tmp_path, 10)
    cut[0]["asset_id"] = shot
    assert [row.asset_id for row in searched(source, cut).bursts[shot]] == others[::2]


def _undescribed(source, asset_id):
    row = source.audience_annotations[asset_id]
    source.audience_annotations[asset_id] = replace(row, description=None)


CHANGES: dict[str, tuple[str, Callable]] = {
    "archived": ("timeline", lambda s, a: setattr(s.assets[a], "is_archived", True)),
    "hidden": ("timeline", lambda s, a: setattr(s.assets[a], "visibility", "hidden")),
    "locked": ("timeline", lambda s, a: setattr(s.assets[a], "visibility", "locked")),
    "never used by the owner": ("owner", _flag),
    "a screen": (
        "document",
        lambda s, a: s.annotations.update({a: s.annotations[a] + " | screen=yes"}),
    ),
    "a document": (
        "document",
        lambda s, a: s.annotations.update({a: s.annotations[a] + " | document=table"}),
    ),
    "an identity card": ("document", lambda s, a: caption(s, a, "A person holding a passport.")),
    "medical care": ("document", lambda s, a: caption(s, a, "A child with a bandage on the arm.")),
    "a bedroom": ("private room", lambda s, a: heads(s, a, venue="bedroom")),
    "a bathroom": ("private room", lambda s, a: heads(s, a, venue="private_facility")),
    "a bath": ("private", lambda s, a: caption(s, a, "A baby sitting in a bathtub.")),
    "a nappy change": ("private", lambda s, a: caption(s, a, "A person changing a diaper.")),
    "private text": (
        "private",
        lambda s, a: caption(s, a, "A person beside a wall with phone numbers."),
    ),
    "a plate": (
        "number plate",
        lambda s, a: caption(s, a, "A person near a car, its license plate in view."),
    ),
    "an object": ("weak", lambda s, a: heads(s, a, frame_kind="body_part_closeup", people="none")),
    "a dark picture": (
        "weak",
        lambda s, a: s.annotations.update({a: s.annotations[a] + " | DARK"}),
    ),
    "a blurred picture": (
        "blurred",
        lambda s, a: s.annotations.update({a: s.annotations[a] + " | SOFT (blurry)"}),
    ),
    "never measured": ("facts", lambda s, a: s.pixel_facts.pop(a)),
    **{
        f"no {name}": ("facts", lambda s, a, name=name: forget_head(s, a, name))
        for name in (
            "frame_kind",
            "screen",
            "uncovered_person",
            "venue",
            "doc_docling",
            "nsfw_marqo",
        )
    },
    "no description": ("facts", lambda s, a: _undescribed(s, a)),
}


@pytest.mark.parametrize("change", CHANGES)
def test_a_picture_with_anything_against_it_stays_out(tmp_path, change):
    reason, spoil = CHANGES[change]
    source = library(tmp_path)
    picture = usable(film(source))[3]

    spoil(source, picture)
    result = film(source)

    assert picture not in usable(result)
    assert picture not in [asset_id for asset_id, _ in shots(result)]
    assert why_not(result, picture) == reason
    assert usable(result)


@pytest.mark.parametrize(
    "seen",
    [
        "A red car on a street.",
        "A motorcycle parked by the sea.",
        "A yellow van in front of a mountain.",
        "A small dog asleep on a scooter.",
    ],
)
def test_a_vehicle_without_a_plate_to_read_is_a_picture_like_any_other(tmp_path, seen):
    source = library(tmp_path)
    picture = usable(film(source))[3]
    caption(source, picture, seen)

    assert picture in usable(film(source))


def test_a_film_says_what_kinds_of_picture_it_shows(tmp_path):
    """A library of pets has no people to put first: its pets are what the film shows."""
    source = library(tmp_path)
    for asset_id in source.assets:
        heads(source, asset_id, frame_kind="lone_everyday_object", people="one")
        caption(source, asset_id, "A small dog lies on the grass.")
        source.assets[asset_id].people, source.assets[asset_id].faces = [], []
    result = film(source)
    visitor = usable(result)[3]
    heads(source, visitor, frame_kind="people_moment")
    source.assets[visitor].people = [Person(id="visitor")]

    found = extras(film(source))

    assert found["kinds"] == {"lone_everyday_object": len(shots(result))}
    kinds = {row["asset_id"]: row["kind"] for row in found["extras"]}
    assert kinds.pop(visitor) == "people_moment with a face"
    assert set(kinds.values()) == {"lone_everyday_object"}


def test_every_refusal_has_words_for_the_reader(tmp_path):
    assert {reason for reason, _ in CHANGES.values()} <= REFUSALS.keys()


@pytest.mark.parametrize(("confidence", "kept"), [(0.19, True), (0.2, False), (0.45, False)])
def test_the_exposure_head_s_grey_zone_is_enough_to_stay_out(tmp_path, confidence, kept):
    source = library(tmp_path)
    picture = usable(film(source))[3]
    with source.store.begin() as connection:
        connection.execute(
            sa.update(head_facts)
            .where(head_facts.c.asset_id == picture)
            .values(confidence=confidence)
        )

    result = film(source)

    assert (picture in usable(result)) is kept
    assert why_not(result, picture) == (None if kept else "exposure")


def on_a_nas(source, **changed):
    """The same library where nothing described a picture: no captions, no large detector."""
    records = {
        key: replace(
            row,
            description=None,
            heads=tuple(h for h in row.heads if h[0] not in {"doc_docling", "nsfw_marqo"}),
        )
        for key, row in source.audience_annotations.items()
    }
    config = Config(tier="basic", editorial={"strict_sharing": True})
    return replace(source, config=config, audience_annotations=records, **changed)


def test_an_install_without_captions_or_a_model_finds_extra_pictures(tmp_path):
    source = on_a_nas(library(tmp_path), gps={}, store=None)

    assert usable(film(source))


def test_bare_skin_alone_follows_the_film_s_own_audience_check(tmp_path):
    source = library(tmp_path)
    cut, picture = film(source).plan["carriers"], usable(film(source))[3]
    heads(source, picture, uncovered_person="yes")
    source = on_a_nas(source)

    family = beside(source, cut)
    shared = beside(replace(source, audience="shareable"), cut)

    assert picture in [row["asset_id"] for row in family["extras"]]
    assert shared["extras"]
    assert shared["refused"]["exposure"] == [picture]


def test_asking_about_an_extra_picture_holds_nothing_against_a_later_film(tmp_path):
    source = library(tmp_path)
    cut, picture = film(source).plan["carriers"], usable(film(source))[3]
    shared = on_a_nas(source, audience="shareable")
    shared.shareability_flags[picture] = (FlagRow(picture, "review", "", "owner"),)
    bank = AudienceBank(source.store, answerer="rules")
    held = read_rows(source.store, "audience_holds")

    assert beside(shared, cut, bank=bank)["refused"]["audience"] == [picture]
    bank.flush()

    assert bank.held(picture) is None
    assert read_rows(source.store, "audience_holds") == held


@pytest.mark.parametrize("copied", ["shot", "extra"])
def test_a_near_copy_of_a_picture_shown_stays_out(tmp_path, copied):
    source = library(tmp_path)
    today = film(source)
    picture, other = usable(today)[3], usable(today)[8]
    shown = shots(today)[0][0] if copied == "shot" else other
    near = f"{int(_apart(shown), 16) ^ 0b111:016x}"

    result = film(source, thumbnail_hash=lambda a: near if a == picture else _apart(a))

    if copied == "shot":
        assert why_not(result, picture) == "repeat"
    else:
        assert len({picture, other} & set(usable(result))) == 1


def test_another_view_of_the_same_scene_stays_out(tmp_path):
    source = library(tmp_path)
    today = film(source)
    picture, shot = usable(today)[3], shots(today)[0][0]
    order = {asset_id: n for n, asset_id in enumerate(sorted(source.assets))}

    def scene(asset_id):
        vector = np.zeros(len(order))
        vector[order[shot if asset_id == picture else asset_id]] = 1.0
        return vector

    assert why_not(film(source, scene_print=scene), picture) == "repeat"


def _all_alike(source, likeness, closer):
    """Scene prints that are all ``likeness`` apart, but for the pairs of ``closer``."""
    order = {asset_id: n for n, asset_id in enumerate(sorted(source.assets), 1)}

    def own(asset_id):
        vector = np.zeros(len(order) + 1)
        vector[0], vector[order[asset_id]] = np.sqrt(likeness), np.sqrt(1 - likeness)
        return vector

    def scene(asset_id):
        if asset_id not in closer:
            return own(asset_id)
        shot, alike = closer[asset_id]
        aside = np.zeros(len(order) + 1)
        aside[order[asset_id]] = 1.0
        return alike * own(shot) + np.sqrt(1 - alike**2) * aside

    return scene


@pytest.mark.parametrize("product", ["special_day", "monthly_highlights"])
@pytest.mark.parametrize("alike", [0.72, 0.87])
def test_at_an_event_that_looks_alike_all_day_the_shots_say_what_a_repeat_is(
    tmp_path, product, alike
):
    """Every shot of a ride shows the same road: its finish is no repeat of its start."""
    source = library(tmp_path, days=1, pictures=8, product=product)
    today = film(source)
    picture, shot = usable(today)[1], shots(today)[0][0]
    scene = _all_alike(source, 0.75, {picture: (shot, alike)})

    found = beside(source, today.plan["carriers"], scene_print=scene)

    stays_out = picture in found["refused"].get("repeat", ())
    assert stays_out is (product != "special_day" or alike > 0.75)


@pytest.mark.parametrize("failure", ["missing", "error"])
def test_a_preview_that_does_not_load_costs_that_picture_alone(tmp_path, failure):
    source = library(tmp_path)
    today = film(source)
    picture = usable(today)[3]

    def preview(asset_id):
        if asset_id != picture:
            return _apart(asset_id)
        if failure == "error":
            raise OSError("the preview is gone")
        return None

    found = beside(source, today.plan["carriers"], thumbnail_hash=preview)

    assert found["refused"]["preview"] == [picture]
    assert len(found["extras"]) >= len(usable(today)) - 1


def test_a_picture_whose_facts_cannot_be_read_costs_the_others_nothing(tmp_path):
    source = library(tmp_path)
    today = film(source)
    picture = usable(today)[3]

    def prepare(carriers):
        if any(row["asset_id"] == picture for row in carriers):
            raise OSError("the caption server gave up")
        return False

    found = beside(source, today.plan["carriers"], prepare_candidates=prepare)

    assert found["refused"]["facts"] == [picture]
    assert len(found["extras"]) == len(usable(today)) - 1


def test_a_face_that_is_sharp_answers_for_a_soft_frame(tmp_path):
    source = library(tmp_path)
    picture = usable(film(source))[3]
    source.annotations[picture] += " | SOFT (blurry)"

    assert picture in usable(film(source, subject_reading=lambda _asset: "face sharp"))
    blurred = film(
        source, subject_reading=lambda a: "face blurred" if a.id == picture else "no face"
    )
    assert why_not(blurred, picture) == "blurred"


def test_a_search_that_breaks_leaves_the_film_as_it_is(tmp_path, caplog, monkeypatch):
    source = library(tmp_path)
    today = film(replace(source, extra_pictures=None))

    def broken(*_args):
        raise RuntimeError("a bug in a rule")

    monkeypatch.setattr(
        "immich_memories.analysis.structure.extra_picture_rules.ExtraPictureRules.candidates",
        broken,
    )
    result = film(source)

    assert shots(result) == shots(today)
    assert extras(result)["extras"] == []
    assert "made without them" in caplog.text


def test_a_library_with_nothing_left_over_has_no_extra_picture(tmp_path):
    source = library(tmp_path, days=3, pictures=1, seconds=60)

    found = extras(film(source))

    assert len(found["extras"]) + sum(map(len, found["refused"].values())) <= 6


def about_robin(tmp_path, *, relatives=()):
    """A film about one person, whose period also holds pictures without them."""
    source = library(tmp_path, product="person_spotlight")
    robin = Person(id="person-Robin", name="Robin")
    context = {ids[-1] for ids in source.moment_asset_ids.values()}
    for asset_id, asset in source.assets.items():
        asset.people = [] if asset_id in context else [robin]
    case = replace(
        source.case,
        people=("Robin",),
        resolved_person_condition=PersonExpression("person", value="person-Robin"),
    )
    source = replace(
        source,
        case=case,
        intent=build_editorial_intent(
            case.product, case.ranges, brief=case.brief, people=case.people
        ),
        moment_asset_ids={
            alias: tuple(a for a in ids if a not in context)
            for alias, ids in source.moment_asset_ids.items()
        },
    )
    return source, sorted(context)


def test_in_a_film_about_a_person_a_picture_without_them_needs_a_reason(tmp_path):
    source, context = about_robin(tmp_path)
    sister, stranger, scenery, animal = context[:4]
    source.annotations[sister] += " | with Sky (daughter)"
    source.assets[stranger].people = [Person(id="person-Other", name="Other")]
    for asset_id, text in ((scenery, "A lake below mountains."), (animal, "A dog by a lake.")):
        heads(source, asset_id, frame_kind="place_or_scenery", people="none")
        caption(source, asset_id, text)

    result = film(source)

    who = {row["asset_id"]: row["who"] for row in extras(result)["extras"]}
    assert who.get(sister) == "close family"
    assert who.get(scenery) == "scenery"
    assert why_not(result, stranger) == "person"
    assert why_not(result, animal) == "person"
    assert set(who.values()) == {"the film's person", "close family", "scenery"}


def test_without_a_family_tree_whoever_stands_beside_the_person_is_near_enough(tmp_path):
    source, context = about_robin(tmp_path)
    friend, stranger = context[:2]
    someone = Person(id="person-Friend", name="Friend")
    source.assets[friend].people = [someone]
    source.assets[stranger].people = [Person(id="person-Other", name="Other")]
    beside_them = next(iter(source.moment_asset_ids.values()))[0]
    source.assets[beside_them].people = [*source.assets[beside_them].people, someone]

    result = film(source)

    who = {row["asset_id"]: row["who"] for row in extras(result)["extras"]}
    assert who.get(friend) == "company"
    assert why_not(result, stranger) == "person"


def test_a_picture_outside_the_film_s_dates_never_joins_it(tmp_path):
    source, context = about_robin(tmp_path)
    source.annotations[context[0]] += " | with Sky (daughter)"
    source.assets[context[0]].file_created_at += timedelta(days=60)

    result = film(source)

    assert context[0] not in chain(usable(result), *extras(result)["refused"].values())


def test_any_other_film_keeps_to_the_pictures_it_could_choose(tmp_path):
    source, context = about_robin(tmp_path)
    source = replace(source, case=replace(source.case, resolved_person_condition=None))

    result = film(source)

    assert not set(context) & {*usable(result), *chain(*extras(result)["refused"].values())}


def test_a_picture_another_part_has_in_mind_goes_through_the_same_checks(tmp_path):
    source, context = about_robin(tmp_path)
    source = replace(source, case=replace(source.case, resolved_person_condition=None))
    fine, plate, *_ = context
    caption(source, plate, "A parked car with its number plate")

    result = film(replace(source, extra_pictures=(fine, plate, "never-seen")))

    offer = GroupMaterial.from_record(extras(result))
    assert offer.why_not(fine) is None
    assert offer.why_not(plate) == "number plate"
    assert offer.why_not("never-seen") == "unknown"
    assert {offer.why_not(other) for other in context[2:]} <= {"unknown"}


def test_a_picture_another_part_has_in_mind_is_looked_at_before_the_rest(tmp_path, at_most):
    source = library(tmp_path)
    cut = film(replace(source, extra_pictures=None)).plan["carriers"]
    everything = beside(source, cut)
    worst = everything["extras"][-1]["asset_id"]

    at_most(1)
    found = beside(replace(source, extra_pictures=(worst,)), cut)

    assert [row["asset_id"] for row in found["extras"]] == [worst]


def test_every_picture_another_part_has_in_mind_is_looked_at_whatever_the_limit(tmp_path, at_most):
    source = library(tmp_path)
    cut = film(replace(source, extra_pictures=None)).plan["carriers"]
    in_mind = tuple(row["asset_id"] for row in beside(source, cut)["extras"][-5:])

    at_most(2)
    found = beside(replace(source, extra_pictures=in_mind), cut)

    assert {row["asset_id"] for row in found["extras"]} == set(in_mind)
    assert found["not_looked_at"] and not set(in_mind) & set(found["not_looked_at"])


def test_thousands_of_pictures_are_searched_without_reading_them_all(tmp_path):
    source = library(tmp_path, days=30, pictures=50)
    cut = [{"asset_id": ids[0]} for ids in source.moment_asset_ids.values()]
    read = set()

    def preview(asset_id):
        read.add(asset_id)
        return _apart(asset_id)

    found = beside(source, cut, thumbnail_hash=preview)

    assert len(source.assets) == 3000
    assert len(found["extras"]) == 1000
    assert len(read) == 1000 + len(cut)


def test_pictures_have_the_story_in_common_that_the_film_tells_with_them(tmp_path):
    source = library(tmp_path)

    result = film(source)
    found = GroupMaterial.from_record(extras(result))

    day = {key: asset.local_taken_at.date() for key, asset in source.assets.items()}
    story = found.ties
    told = {story[key] for key, _seconds in shots(result) if key in story}
    assert len(told) > 1
    assert {story[extra.asset_id] for extra in found.extras if extra.asset_id in story} <= told
    for one, two in combinations(story, 2):
        assert day[one] != day[two] or story[one] == story[two]


@pytest.fixture
def at_the_lake(tmp_path):
    """A month with four days at a lake, whose pictures say so, and its film, asked for themes."""
    source = _with_themes(library(tmp_path, days=24, pictures=6, seconds=60))
    versions = Config(tier="gpu").editorial.active_head_versions
    lake = [
        key for key, asset in source.assets.items() if asset.local_taken_at.day in (4, 9, 14, 19)
    ]
    said = {key: f"a scene{n} with a thing{n}" for n, key in enumerate(source.assets)}
    said |= dict.fromkeys(lake, "a kayak on a lake beside a jetty")
    model = source.config.editorial.description_model
    add_rows(
        source.bank_store,
        "descriptions",
        *({"asset_id": key, "model": model, "text": text} for key, text in said.items()),
    )
    add_rows(
        source.bank_store,
        "head_facts",
        *(
            _exposure(key, 0.9)
            | {"head": "location", "version": versions["location"], "label": "outdoor"}
            for key in source.assets
        ),
    )
    return source, film(replace(source, extra_pictures=None)).plan["carriers"], lake


def _in_common(source, scene_of):
    """Scene prints where two pictures of one scene, by the name it has here, are alike by 0.7."""
    order = {asset_id: n for n, asset_id in enumerate(sorted(source.assets))}
    names = {name: n for n, name in enumerate(sorted({*map(scene_of, order)} - {None}))}

    def scene(asset_id):
        vector = np.zeros(len(order) + len(names))
        name = scene_of(asset_id)
        if name is not None:
            vector[len(order) + names[name]] = 0.7**0.5
        vector[order[asset_id]] = 1.0 if name is None else 0.3**0.5
        return vector

    return scene


def _with_themes(source):
    return replace(source, looks_for=source.looks_for | {THEMES})


def test_a_theme_shows_the_next_best_in_the_place_of_what_may_not_be_shown(at_the_lake):
    source, cut, lake = at_the_lake

    def themes(unreadable=()):
        def digest(asset_id):
            return None if asset_id in unreadable else _apart(asset_id)

        return beside(source, cut, thumbnail_hash=digest)["themes"]

    (first,) = themes()
    assert set(first["extras"]) <= set(lake)
    lost = first["extras"][:2]
    (second,) = themes(unreadable=lost)

    assert not set(lost) & set(second["extras"])
    assert set(second["extras"]) - set(first["extras"])


@pytest.mark.parametrize("alike", ["the lake", "everything", "nothing"])
def test_themes_change_nothing_of_what_other_groups_are_offered(at_the_lake, alike):
    """Two pictures alike by 0.7 are one scene, whatever the days between them."""
    source, cut, lake = at_the_lake
    same = {"the lake": lake, "everything": source.assets, "nothing": ()}[alike]
    scene = _in_common(source, lambda key: "one" if key in same else None)

    plain = beside(replace(source, looks_for=source.looks_for - {THEMES}), cut, scene_print=scene)
    themed = beside(source, cut, scene_print=scene)

    assert {name: themed[name] for name in ("photos", "extras", "ties")} == {
        name: plain[name] for name in ("photos", "extras", "ties")
    }
    if alike != "nothing":
        assert not set(same) & {row["asset_id"] for row in plain["extras"]}
        assert set(same) & set(plain["refused"]["repeat"])
    assert not plain.keys() & {"themes", "of_themes", "alike"}


def test_a_theme_shows_a_place_again_on_another_day_and_never_twice_of_one(at_the_lake):
    """The first picture of every morning at the lake is one view, the second another; the last
    two of a day are the same one."""
    source, cut, lake = at_the_lake
    views = {key: "last" if key[-1] in "45" else key.partition("-")[2] for key in lake}
    scene = _in_common(source, views.get)

    found = beside(source, cut, scene_print=scene)

    (theme,) = found["themes"]
    of_themes = {row["asset_id"] for row in found["of_themes"]}
    assert of_themes & set(theme["extras"])
    assert not of_themes & {row["asset_id"] for row in found["extras"]}
    in_film = {row["asset_id"] for row in cut} & set(lake)
    shown = [(key.partition("-")[0], views[key]) for key in (*in_film, *theme["extras"])]
    assert len(set(shown)) == len(shown)
    assert len({view for _day, view in shown}) < len(shown)


def test_a_theme_never_shows_what_looks_like_a_shot_of_something_else(at_the_lake):
    source, cut, lake = at_the_lake
    other = next(row["asset_id"] for row in cut if row["asset_id"] not in lake)
    scene = _in_common(source, lambda key: "one" if key in (*lake, other) else None)

    assert not beside(source, cut, scene_print=scene).get("of_themes")


def test_another_group_never_shows_what_looks_like_a_picture_of_a_theme(at_the_lake):
    source, cut, lake = at_the_lake
    left = [key for key in source.assets if key not in {row["asset_id"] for row in cut}]
    other = next(key for key in left if key not in lake)
    at = [key for key in left if key in lake]
    # Alike with that one, and not with the film's own shots of the lake.
    scene = _in_common(source, lambda key: "one" if key in (*at, other) else None)
    # Looked at before all others.
    source = replace(source, extra_pictures=(other,))

    offer = GroupMaterial.from_record(beside(source, cut, scene_print=scene))

    kept = [extra.asset_id for extra in offer.of_themes]
    assert kept and other in {extra.asset_id for extra in offer.extras}
    assert other not in {extra.asset_id for extra in offer.without(kept[:1]).extras}
    assert not offer.without([other]).of_themes
    assert offer.without([lake[0]]).of_themes


def test_how_alike_two_extra_pictures_are_is_known_where_they_were_compared(tmp_path):
    source = library(tmp_path)
    cut = film(source).plan["carriers"]
    order = {asset_id: n for n, asset_id in enumerate(sorted(source.assets), start=1)}

    def scene(asset_id):
        print_ = np.zeros(len(order) + 1)
        print_[[0, order[asset_id]]] = 0.5**0.5
        return print_

    found = searched(source, cut, scene_print=scene)
    one, other = (extra.asset_id for extra in found.extras[:2])
    assert found.likeness(one, other) == pytest.approx(0.5)
    assert searched(source, cut).likeness(one, other) is None


def test_a_page_stays_out_of_the_cut_and_its_groups_even_with_people(tmp_path):
    import cv2
    import numpy as np

    source = library(tmp_path)
    before = film(source)
    extra = next(key for key in usable(before) if not source.assets[key].is_favorite)
    opening = shots(before)[0][0]
    source.assets[opening].is_favorite = False
    heads(source, extra, frame_kind="screen_or_document")
    heads(source, opening, frame_kind="meaningful_record", people="small-group")
    sheet = np.full((600, 460, 3), 205, dtype=np.uint8)
    for y in range(60, 570, 32):
        cv2.putText(sheet, "Bring your ticket to the door", (35, y), 0, 0.7, (35, 35, 35), 2)
    card = sheet.copy()
    cv2.rectangle(card, (36, 90), (388, 308), (60, 80, 155), -1)
    previews = {
        opening: cv2.imencode(".jpg", card)[1].tobytes(),
        extra: cv2.imencode(".jpg", np.rot90(sheet))[1].tobytes(),
    }
    result = film(source, cached_preview=previews.get)
    assert why_not(result, extra) == "document"
    assert not {extra, opening}.intersection(usable(result))
    assert not {extra, opening}.intersection(key for key, _ in shots(result))
    assert usable(result)


@pytest.mark.parametrize("subject", ["sign", "medal", "cake", "unreadable", "missing"])
def test_writing_on_an_object_does_not_make_it_a_page(subject):
    import cv2
    import numpy as np

    from immich_memories.analysis.corpus.written_pages import page_of_writing

    if subject in {"unreadable", "missing"}:
        assert not page_of_writing(b"broken" if subject == "unreadable" else None)
        return
    scene = np.full((480, 640, 3), 235, np.uint8)
    if subject == "medal":
        cv2.circle(scene, (320, 240), 160, (65, 182, 214), -1)
    elif subject == "cake":
        cv2.ellipse(scene, (320, 240), (230, 154), 0, 0, 360, (180, 201, 245), -1)
    else:
        cv2.rectangle(scene, (64, 128), (576, 352), (30, 30, 30), 7)
    cv2.putText(scene, "First place", (190, 255), 0, 1.4, (45, 45, 45), 3)
    assert not page_of_writing(cv2.imencode(".jpg", scene)[1].tobytes())
