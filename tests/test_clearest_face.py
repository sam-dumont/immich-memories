"""Between two shots of one moment, the one that shows its people clearest wins."""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from PIL import Image, ImageFilter

from immich_memories.analysis.corpus.duplicate_hashing import compute_thumbnail_hash
from immich_memories.analysis.facts.clearest_face import FaceView, among, clearness, face_view
from immich_memories.analysis.facts.subject_framing import FaceBox
from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.film.material import UnitBuilder, read_wall
from immich_memories.analysis.preparation.face_views import FaceViews
from immich_memories.analysis.preparation.subject_sharpness import (
    FACE_BLURRED,
    FACE_SHARP,
    NO_FACE,
    NOT_MEASURED,
)
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.api.models import Person
from immich_memories.photos.burst_dedup import PhotoCandidate, drop_burst_duplicates
from tests.annotation_rows import add_rows, annotation_store
from tests.conftest import make_asset
from tests.editorial_story_fixtures import ControlledStoryJudge
from tests.test_editorial_duration_planner_integration import source as film_source
from tests.test_editorial_event_motion_material import live_source

SCENE = "ff00ff00ff00ff00"


def _face(size, *, at=(0.5, 0.5), who=None):
    x, y = at
    return FaceBox(
        x - size / 2, y - size / 2, x + size / 2, y + size / 2, named=bool(who), person_id=who
    )


def _view(*faces, sharp=None, subjects=None):
    return face_view(faces, sharp or [1.0] * len(faces), subjects)


def test_a_known_person_comes_before_a_larger_stranger():
    assert _view(_face(0.05, who="kim")) > _view(_face(0.4))


def test_a_large_sharp_face_beats_a_tiny_one_at_the_edge():
    tiny = _view(_face(0.02, at=(0.985, 0.5), who="kim"), _face(0.2))

    assert _view(_face(0.08, who="kim")) > tiny


def test_a_sharp_face_beats_a_slightly_larger_blurred_one():
    assert _view(_face(0.18, who="kim")) > _view(_face(0.2, who="kim"), sharp=[0.3])


def test_a_face_against_the_edge_counts_for_less():
    assert clearness(_face(0.1), 1.0) > clearness(_face(0.1, at=(0.95, 0.5)), 1.0)


def test_nobody_is_lost_for_one_larger_face():
    both = _view(_face(0.1, at=(0.3, 0.5), who="kim"), _face(0.1, at=(0.7, 0.5), who="robin"))

    assert both > _view(_face(0.2, who="kim"))


def test_with_nobody_known_the_clearest_face_wins():
    assert _view(_face(0.2)) > _view(_face(0.1)) > _view()


def test_a_film_about_somebody_looks_at_them_first():
    robin, kim = (
        _view(_face(0.3, who="robin"), subjects={"kim"}),
        _view(_face(0.1, who="kim"), subjects={"kim"}),
    )

    assert kim > robin


def _burst(views, *scores, starred=None):
    start = datetime(2026, 6, 14, tzinfo=UTC)
    photos = [
        PhotoCandidate(key, start + timedelta(seconds=n), SCENE, score, key == starred)
        for n, (key, score) in enumerate(zip(views, scores, strict=True))
    ]
    return drop_burst_duplicates(
        photos, window_seconds=300, hash_threshold=8, faces=views.__getitem__
    )


def test_a_face_hardly_clearer_decides_nothing():
    """The same face reads a little different in every shot: then the order is as without faces."""
    assert among([FaceView(0.45, 0.45), FaceView(0.48, 0.48)]) == [0.48, 0.48]
    assert among([FaceView(0.2, 0.2), FaceView(0.48, 0.48)]) == [0.2, 0.48]


def test_a_stranger_counts_only_where_nobody_is_known():
    assert among([FaceView(0.2, 0.9), FaceView(0.4, 0.4)]) == [0.2, 0.4]
    assert among([FaceView(0.0, 0.9), FaceView(0.0, 0.4)]) == [0.9, 0.4]


def test_better_light_never_drops_the_shot_with_somebody_known():
    views = {"without": FaceView(0.0, 0.5), "kim": FaceView(0.2, 0.2)}

    assert _burst(views, 900.0, 100.0) == ["kim"]


def test_a_star_stays_first_and_nobody_leaves_the_order_as_it_was():
    views = {"starred": FaceView(), "kim": FaceView(0.4, 0.4)}
    assert _burst(views, 1.0, 5.0, starred="starred") == ["starred"]

    assert _burst({"dull": FaceView(), "crisp": FaceView()}, 1.0, 5.0) == ["crisp"]


def test_an_edited_export_never_replaces_the_original():
    views = {"export": FaceView(0.6, 0.6), "original": FaceView(0.4, 0.4)}

    assert _burst(views, -1.0, 5.0) == ["original"]


def test_a_photo_with_no_twin_is_not_read():
    asked = []
    drop_burst_duplicates(
        [PhotoCandidate("alone", datetime(2026, 6, 14, tzinfo=UTC), SCENE, 1.0)],
        window_seconds=300,
        hash_threshold=8,
        faces=lambda key: asked.append(key) or FaceView(),
    )

    assert not asked


def _preview(blur=0.0):
    noise = np.random.default_rng(1).integers(0, 255, (120, 160), dtype=np.uint8)
    picture = Image.fromarray(noise).resize((800, 600), Image.Resampling.BICUBIC)
    out = io.BytesIO()
    picture.filter(ImageFilter.GaussianBlur(blur)).save(out, "JPEG", quality=92)
    return out.getvalue()


def test_a_film_reads_a_picture_once_and_the_next_film_not_at_all():
    store = annotation_store()
    assets = {name: make_asset(name) for name in ("sharp", "blurred", "nobody")}
    for name in ("sharp", "blurred"):
        box = {"x1": 0.3, "y1": 0.3, "x2": 0.6, "y2": 0.7, "named": True, "person_id": "kim"}
        add_rows(store, "face_boxes", {"asset_id": name, "ordinal": 0} | box)
    previews, read = {"sharp": _preview(), "blurred": _preview(12)}, []

    def preview(asset_id):
        read.append(asset_id)
        return previews.get(asset_id)

    first = FaceViews(store, assets, preview)
    views = {name: first(name) for name in (*assets, "sharp")}
    first.flush()

    assert views["sharp"] > views["blurred"] > views["nobody"] == FaceView()
    assert sorted(read) == ["blurred", "sharp"]
    assert {name: FaceViews(store, assets, preview)(name) for name in assets} == views
    assert sorted(read) == ["blurred", "sharp"]


def test_people_nobody_named_are_looked_for_too():
    """The store keeps no faces for a picture that names nobody, and most libraries name few."""
    assets = {
        "strangers": make_asset("strangers").model_copy(
            update={"people": [Person(id="p1", name="")]}
        ),
        "square": make_asset("square"),
    }
    asked = []

    def faces_of(asset):
        asked.append(asset.id)
        return ((0.3, 0.3, 0.6, 0.7),)

    views = FaceViews(annotation_store(), assets, lambda _a: _preview(), read_faces=faces_of)

    assert views("strangers").anyone > 0 == views("strangers").known
    assert views("square") == FaceView()
    assert asked == ["strangers"]


def test_a_copy_too_dark_to_carry_the_moment_never_replaces_the_one_that_can(tmp_path):
    """It shows them clearer, but the film would never show it."""
    source = live_source(tmp_path, pictures=2, add_context=False)
    dark, clean = sorted(source.assets)
    source = replace(source, annotations={**source.annotations, dark: "DARK"})
    wall = read_wall(source)
    ports = StructurePlannerPorts(
        judge=None,
        thumbnail_hash=lambda _asset: "0" * 16,
        face_view=lambda asset: FaceView(0.4, 0.4) if asset == dark else FaceView(),
    )
    builder = UnitBuilder(source, ports, wall, renderings={}, never_auto=set(), document_sources={})

    [family] = wall.event_assets
    assert [unit["asset_id"] for unit in builder.units_of(family)] == [clean]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(
            _view(_face(0.04, at=(0.98, 0.5), who="kim"), _face(0.4)),
            _view(_face(0.2, who="kim")),
            id="known-person-in-the-middle",
        ),
        pytest.param(_view(_face(0.1)), _view(_face(0.3)), id="nobody-named"),
        pytest.param(_view(_face(0.35), sharp=[0.2]), _view(_face(0.15)), id="smaller-but-sharp"),
    ],
)
def test_the_film_keeps_the_clearest_picture_of_a_burst(tmp_path, first, second):
    captured = film_source(tmp_path, seconds=15, pictures=2)
    a, b = captured.assets.values()
    b.file_created_at = a.file_created_at + timedelta(seconds=1)
    views = {a.id: first, b.id: second}
    ports = StructurePlannerPorts(
        judge=ControlledStoryJudge(),
        thumbnail_hash=lambda _asset: SCENE,
        face_view=views.__getitem__,
    )

    plan = plan_structure(captured, ports).plan

    assert [shot["asset_id"] for shot in plan["carriers"]] == [b.id]


@pytest.mark.parametrize("burst", [True, False], ids=["burst", "moment"])
@pytest.mark.parametrize(
    ("reading", "extra", "wins"),
    [
        (FACE_SHARP, "", True),
        (FACE_SHARP, " | DARK", False),
        (FACE_BLURRED, "", False),
        (NOT_MEASURED, "", False),
        (NO_FACE, "", False),
    ],
)
def test_only_a_sharp_face_can_clear_a_blurred_background(tmp_path, burst, reading, extra, wins):
    captured = film_source(tmp_path, seconds=15, pictures=2)
    crowd, portrait = captured.assets.values()
    portrait.file_created_at = crowd.file_created_at + timedelta(seconds=1)
    captured.annotations[portrait.id] += " | SOFT (blurry)" + extra
    views = {crowd.id: FaceView(0.05, 0.8), portrait.id: FaceView(0.6, 0.6)}
    if reading == NO_FACE:
        views = dict.fromkeys(views, FaceView())
    ports = StructurePlannerPorts(
        judge=NoModelJudge(),
        rules=RuleStructureReader(captured),
        thumbnail_hash=lambda key: SCENE if burst or key == crowd.id else "0" * 16,
        face_view=views.__getitem__,
        subject_reading=lambda _asset: reading,
    )

    plan = plan_structure(captured, ports).plan

    assert plan["carriers"][0]["asset_id"] == (portrait.id if wins else crowd.id)


@pytest.mark.parametrize("pictures", [1, 2])
def test_no_face_comparison_for_a_moment_with_no_eligible_frame(tmp_path, pictures):
    captured = film_source(tmp_path, seconds=15, pictures=pictures)
    for key in captured.assets:
        captured.annotations[key] += " | SOFT (blurry)"
    asked = []
    ports = StructurePlannerPorts(
        judge=None,
        thumbnail_hash=lambda _key: None,
        face_view=lambda key: asked.append(key) or FaceView(0.6, 0.6),
        subject_reading=lambda _asset: FACE_SHARP,
    )
    wall = read_wall(captured)
    builder = UnitBuilder(
        captured, ports, wall, renderings={}, never_auto=set(), document_sources={}
    )

    [family] = wall.event_assets
    builder.units_of(family)
    assert not asked


def test_a_truncated_preview_cannot_stop_a_cut_or_hide_a_later_repair(tmp_path):
    captured = film_source(tmp_path, seconds=15, pictures=2)
    first, second = captured.assets.values()
    second.file_created_at = first.file_created_at + timedelta(seconds=1)
    store = annotation_store()
    for asset in (first, second):
        add_rows(
            store,
            "face_boxes",
            {"asset_id": asset.id, "x1": 0.3, "y1": 0.3, "x2": 0.6, "y2": 0.7, "named": True},
        )
    sharp = _preview()
    previews = {first.id: sharp[:-2], second.id: sharp}
    views = FaceViews(store, captured.assets, previews.get)
    ports = StructurePlannerPorts(
        judge=NoModelJudge(),
        rules=RuleStructureReader(captured),
        thumbnail_hash=lambda key: compute_thumbnail_hash(previews[key]) or None,
        face_view=views,
    )

    plan = plan_structure(captured, ports).plan
    views.flush()

    assert [shot["asset_id"] for shot in plan["carriers"]] == [second.id]
    previews[first.id] = sharp
    repaired = FaceViews(store, captured.assets, previews.get)
    assert repaired(first.id) == repaired(second.id) > views(first.id)
