"""Late clip evidence changes how the retained photograph plays."""

from dataclasses import replace
from functools import partial
from types import SimpleNamespace

import pytest

from immich_memories.analysis.clips.motion_facts import DemandedMotionResolver
from immich_memories.analysis.clips.speech import resolve_speech_cuts
from immich_memories.analysis.film.contract import StructurePlannerPorts
from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
from immich_memories.analysis.structure import cut_invariants, planner
from immich_memories.analysis.structure.finishing import refuse_still_videos
from immich_memories.analysis.structure.planner import plan_structure
from immich_memories.api.models import AssetType
from tests.annotation_rows import annotation_store
from tests.conftest import make_asset
from tests.test_editorial_duration_planner_integration import source


def test_fresh_live_frame_quality_changes_playback_but_keeps_the_photo(tmp_path):
    captured = source(tmp_path, seconds=60, pictures=8)
    companions = {}
    for asset in captured.assets.values():
        asset.is_favorite = True
        asset.live_photo_video_id = "clip-" + asset.id
        companions[asset.live_photo_video_id] = make_asset(
            asset.live_photo_video_id, duration=3.003, file_created_at=asset.file_created_at
        )
    captured = replace(captured, companion_assets=companions)
    ports = StructurePlannerPorts(
        judge=NoModelJudge(),
        rules=RuleStructureReader(captured),
        thumbnail_hash=lambda _: None,
        # WHY: measuring a clip downloads it; every clip here moves.
        resolve_motion=lambda shots: (
            [shot | {"residual": 9.0, "motion_assessed": True} for shot in shots],
            {},
        ),
        # WHY: the speech detector is external; keep production's interval binding so
        # the NAS draft has exact endpoints before new frame evidence changes playback.
        resolve_speech=partial(resolve_speech_cuts, regions_for=lambda _: [(2.8, 3.003)], buffer=0),
    )
    baseline = plan_structure(captured, ports)
    assert any(c["kind"] == "live-motion" for c in baseline.plan["carriers"])
    assert all("end_time" in c for c in baseline.plan["carriers"])

    # WHY: frame classification is the external boundary; the real planner must
    # apply its late result to carriers already chosen by the NAS draft.
    def refine(current, draft):
        enriched = replace(current, clip_frames=dict.fromkeys(companions, "subject_often_missing"))
        return enriched, replace(ports, rules=RuleStructureReader(enriched), draft=draft)

    result = plan_structure(captured, replace(ports, refine=refine))
    assert {c["asset_id"] for c in result.plan["carriers"]} == {
        c["asset_id"] for c in baseline.plan["carriers"]
    }
    assert all(c["kind"] == "live-still" for c in result.plan["carriers"])


def test_unchanged_bursts_are_reported_once_across_draft_and_refinement(tmp_path, caplog):
    import logging

    captured = source(tmp_path, seconds=30, pictures=8)
    captured.config.photos.burst_window_seconds = 1200
    ports = StructurePlannerPorts(
        judge=NoModelJudge(),
        rules=RuleStructureReader(captured),
        thumbnail_hash=lambda key: "0000000000000000" if key.endswith(("000", "001")) else None,
    )
    refinements = []

    def refine(current, draft):
        refinements.append(draft)
        return current, replace(ports, draft=draft)

    with caplog.at_level(logging.INFO):
        result = plan_structure(captured, replace(ports, refine=refine))

    assert len(refinements) == 1
    assert result.plan["carriers"]
    messages = [r.getMessage() for r in caplog.records if "Burst de-duplication:" in r.getMessage()]
    assert len(messages) == 1
    assert "1 of 8 photos dropped" in messages[0]


def _a_video(asset):
    asset.type = AssetType.VIDEO
    asset.duration_seconds = 6.0


def _a_live_photo(asset):
    asset.live_photo_video_id = f"{asset.id}-clip"


@pytest.mark.feature("selection.same-film-again")
@pytest.mark.parametrize("becomes", [_a_video, _a_live_photo])
def test_a_draft_does_not_read_what_earlier_films_found_inside_a_clip(becomes, tmp_path):
    captured = source(tmp_path, seconds=30, pictures=8)
    asset = next(iter(captured.assets.values()))
    becomes(asset)
    clip = asset.live_photo_video_id or asset.id
    captured = replace(
        captured,
        motion_residuals={asset.id: {"residual": 0.0}},
        speech_regions={clip: ((0.0, 1.0),)},
        clip_frames={clip: "nothing"},
    )
    ports = StructurePlannerPorts(
        judge=NoModelJudge(), rules=RuleStructureReader(captured), thumbnail_hash=lambda _: None
    )
    seen = []

    def refine(current, draft):
        seen.append((current.motion_residuals, current.speech_regions, current.clip_frames))
        return current, replace(ports, draft=draft)

    plan_structure(captured, replace(ports, refine=refine))

    assert seen == [({}, {}, {})]


class _Gates:
    """The standing gate, answering from a list of the pictures that stand alone."""

    def __init__(self, *alone):
        self.alone = alone

    def settle(self, shots, tier_of):
        assert not tier_of

    def stands_alone(self, shot, tier_of):
        return shot["asset_id"] in self.alone


@pytest.mark.feature("selection.same-film-again")
def test_a_video_measured_as_standing_still_needs_a_picture_that_stands_alone():
    kinds = {"moves": "video", "weak": "video", "good": "video", "asked": "video", "photo": "still"}
    run = SimpleNamespace(
        carriers=[{"asset_id": key, "kind": kind} for key, kind in kinds.items()], cut_carriers=[]
    )
    measured = {key: {"residual": 9.0 if key == "moves" else 0.0} for key in kinds}

    refuse_still_videos(run, _Gates("good"), measured, protected=["asked"])

    assert [shot["asset_id"] for shot in run.carriers] == ["moves", "good", "asked", "photo"]
    assert [shot["asset_id"] for shot in run.cut_carriers] == ["weak"]


def _live_library(tmp_path, *, pictures, moving=True):
    """Live Photos of which only the later ones move, or none, and what measuring them asks for."""
    captured = source(tmp_path, seconds=12, pictures=pictures)
    companions, asked = {}, []
    for asset in captured.assets.values():
        asset.live_photo_video_id = "clip-" + asset.id
        companions[asset.live_photo_video_id] = make_asset(
            asset.live_photo_video_id, duration=3.003, file_created_at=asset.file_created_at
        )
    later = sorted(captured.assets)[pictures // 2 :] if moving else []
    moving = {f"clip-{key}" for key in later}

    def fetch(clip):
        asked.append(clip)
        return clip.encode()

    # WHY: a clip comes from Immich and its movement from OpenCV; the rest of the measurement,
    # and the store that keeps it, are the real ones.
    resolver = DemandedMotionResolver(
        assets=captured.assets,
        store=annotation_store(),
        fetch_video=fetch,
        measure=lambda clip: {"residual": 9.0 if clip.decode() in moving else 0.0, "frames": 12},
    )
    captured = replace(captured, companion_assets=companions, store=annotation_store())
    return captured, resolver, asked, moving


def _draft_of(captured, resolver):
    ports = StructurePlannerPorts(
        judge=NoModelJudge(),
        rules=RuleStructureReader(captured),
        thumbnail_hash=lambda _: None,
        resolve_motion=resolver,
    )
    seen = []

    def refine(current, draft):
        seen.append((dict(current.motion_residuals), draft.carriers))
        return current, replace(ports, draft=draft)

    plan_structure(captured, replace(ports, refine=refine))
    return seen[0]


@pytest.mark.feature("selection.same-film-again")
def test_the_first_film_knows_as_much_about_live_photos_as_the_second(tmp_path):
    captured, resolver, asked, moving = _live_library(tmp_path, pictures=12)
    first_facts, first = _draft_of(captured, resolver)
    opened = len(asked)

    # Another film measured every Live Photo there is.
    resolver([
        {"motion_candidate": True, "members": [key], "raw_seconds": 3.0} for key in captured.assets
    ])  # fmt: skip
    assert len(asked) == len(captured.assets) > opened
    facts, carriers = _draft_of(captured, resolver)

    assert facts == first_facts
    assert [c["asset_id"] for c in carriers] == [c["asset_id"] for c in first]
    assert 0 < len(facts) < len(captured.assets)


@pytest.mark.feature("selection.same-film-again")
def test_a_draft_picks_again_once_it_knows_which_of_its_live_photos_move(tmp_path):
    captured, resolver, _, moving = _live_library(tmp_path, pictures=12)

    _, unknowing = _draft_of(captured, lambda shots: (shots, {}))
    _, knowing = _draft_of(captured, resolver)

    def moves(shots):
        return sum(f"clip-{c['asset_id']}" in moving for c in shots)

    assert moves(knowing) > moves(unknowing)


@pytest.mark.feature("selection.same-film-again")
def test_a_draft_stands_when_no_clip_can_be_read(tmp_path, monkeypatch):
    # WHY: a run reports a clip nobody could measure and ships the still; tests make that a failure.
    monkeypatch.setattr(cut_invariants, "report_violations", lambda *_args, **_kwargs: None)
    captured, resolver, _, _ = _live_library(tmp_path, pictures=12)
    resolver.fetch_video = lambda _clip: (_ for _ in ()).throw(OSError("gone"))

    facts, carriers = _draft_of(captured, resolver)

    assert facts == {} and carriers


@pytest.mark.feature("selection.same-film-again")
def test_a_draft_keeps_its_first_pictures_when_no_other_live_photo_moves(tmp_path):
    captured, resolver, asked, _ = _live_library(tmp_path, pictures=12, moving=False)

    _, unknowing = _draft_of(captured, lambda shots: (shots, {}))
    _, knowing = _draft_of(captured, resolver)

    assert asked
    assert [c["asset_id"] for c in knowing] == [c["asset_id"] for c in unknowing]


@pytest.mark.feature("selection.same-film-again")
def test_a_draft_made_again_does_not_take_over_when_it_only_loses_a_video(tmp_path, monkeypatch):
    captured, resolver, _, _ = _live_library(tmp_path, pictures=12, moving=False)
    video = sorted(captured.assets)[6]
    captured.companion_assets.pop(captured.assets[video].live_photo_video_id)
    captured.assets[video].live_photo_video_id = None
    _a_video(captured.assets[video])
    draft_with_rules, made = planner._rules_draft, []

    # WHY: a Live Photo that turns out to stand still is shown longer, and in a film that is just
    # full that costs another shot. This small library never gets there, so the second draft
    # loses its video here; the film test with a still Live Photo loses one for real.
    def losing_the_video(asked, ports):
        result = draft_with_rules(asked, ports)
        made.append(result)
        if len(made) == 1:
            return result
        kept = tuple(c for c in result.draft.carriers if c["asset_id"] != video)
        return replace(result, draft=replace(result.draft, carriers=kept))

    monkeypatch.setattr(planner, "_rules_draft", losing_the_video)

    ports = StructurePlannerPorts(
        judge=NoModelJudge(),
        rules=RuleStructureReader(captured),
        thumbnail_hash=lambda _: None,
        resolve_motion=resolver,
    )

    _, drafted = planner._drafted(captured, ports)

    assert len(made) > 1
    assert video in {c["asset_id"] for c in drafted.draft.carriers}
