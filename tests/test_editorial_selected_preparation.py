"""Film-time enrichment belongs to the NAS draft, not its whole source pool (#1397)."""

import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from immich_memories.analysis.captions.contract import validate_envelope
from immich_memories.analysis.captions.requests import _remember_captions
from immich_memories.analysis.preparation.acquire import prepare_editorial_annotations
from immich_memories.analysis.runtime.composition import (
    EditorialRunContext,
    build_editorial_planner,
)
from immich_memories.analysis.runtime.ports import EditorialRuntimePorts
from immich_memories.analysis.runtime.smart_pipeline import SmartPipeline
from immich_memories.analysis.sources.pool import EditorialSourcePool
from immich_memories.cache.thumbnail_cache import ThumbnailCache
from immich_memories.config.loader import Config
from immich_memories.planning.auto_duration import DURATION_FROM_DURATION_FLAG
from immich_memories.timeperiod import DateRange
from tests.test_editorial_detector_frames import requires_ffmpeg
from tests.test_editorial_preparation import successful_ports
from tests.test_editorial_rule_reader import _distinct_preview
from tests.test_editorial_source_route import photo


def _model_effects(source, calls):
    from immich_memories.analysis.film.contract import StructurePlannerPorts
    from immich_memories.analysis.polish.layer import ThinPolish
    from immich_memories.analysis.stories.rule_reader import RuleStructureReader
    from tests.test_editorial_thin_polish_end_to_end import PolishJudge

    calls.append(("effects-tier", (source.config.tier,)))

    # WHY: replace the external prose answers; the runtime, NAS draft, thin layer,
    # gates and evidence bank still run. Canonical episode context has its own tests.
    def context(stories):
        ids = tuple(asset for members in stories.values() for asset in members)
        assert all(source.audience_annotations[asset].description for asset in ids)
        calls.append(("period-context", ids))
        return "A month of family moments.", {}

    return StructurePlannerPorts(
        judge=PolishJudge(),
        rules=RuleStructureReader(source),
        thumbnail_hash=lambda _asset: None,
        thin=ThinPolish(store=source.bank_store, bank_scope=source.case.key, read_period=context),
    )


def _film(
    directory,
    sources,
    *,
    tier,
    descriptions=None,
    activities=None,
    playback=None,
    playback_content=None,
    frame_reader=None,
    motion_reader=None,
    render_timing=None,
    film_screen=None,
    product="monthly_highlights",
    until=datetime(2024, 2, 29, 23, 59, tzinfo=UTC),
    duration_source=DURATION_FROM_DURATION_FLAG,
):
    calls = []
    # A distinct store per `directory`, so two calls with different directories in the same
    # test see two annotation banks -- as two real runs with separate cache directories
    # would -- while calls that reuse the same directory keep sharing warm facts.
    directory.mkdir(parents=True, exist_ok=True)
    os.environ["IMMICH_MEMORIES_DATABASE_URL"] = f"sqlite:///{(directory / 'store.db').resolve()}"
    # WHY: local model providers are external boundaries. Keep acquisition, SQLite,
    # annotation reading and the complete production selector real.
    providers = successful_ports(calls, activities)
    if motion_reader is not None:
        providers = replace(providers, motion=motion_reader)
    if frame_reader is not None:
        providers = replace(providers, clip_frames=frame_reader)
    if descriptions:

        def captions(**kwargs):
            calls.append(("captions", tuple(kwargs["asset_ids"])))
            _remember_captions(
                kwargs["store"],
                {
                    asset_id: validate_envelope(
                        {
                            "description": descriptions.get(asset_id, "People sit together."),
                            "setting": "a room",
                        }
                    )
                    for asset_id in kwargs["asset_ids"]
                },
            )
            return {}

        providers = replace(providers, captions=captions)

    def prepare(**kwargs):
        return prepare_editorial_annotations(**kwargs, ports=providers)

    def read_playback(_client, asset_id, _start, _length):
        if playback is not None:
            playback.add(asset_id)
        if playback_content is not None:
            return playback_content[_start : _start + _length], len(playback_content)
        raise OSError("The synthetic source has no playable clip")

    config = Config(
        tier=tier,
        llm={"enabled": True, "model": "test-prose", "base_url": "http://prose.invalid/v1"}
        if tier == "full"
        else {},
        cache={"directory": str(directory / "cache")},
        analysis={"min_source_short_side": 0},
        editorial={
            "reader": "model" if tier == "full" else "rules",
            "laya_audience": False,
            "preparation": {"tier": "no_captions" if tier == "basic" else "full"},
        },
    )
    window = DateRange(datetime(2024, 2, 1, tzinfo=UTC), until)
    # WHY: the Immich transport supplies synthetic metadata and generated previews;
    # the requested film goes through the same public pipeline as the CLI and UI.
    planner = build_editorial_planner(
        source_pool=EditorialSourcePool(tuple(sources)),
        client=SimpleNamespace(get_asset_faces=lambda _asset_id: []),
        config=config,
        thumbnail_cache=ThumbnailCache(directory / "thumbnails"),
        context=EditorialRunContext(
            "month",
            "A month",
            product,
            (window,),
            60,
            directory / "artifacts",
            render_timing=render_timing,
            film_screen=film_screen,
            duration_source=duration_source,
        ),
        ports=EditorialRuntimePorts(
            load_people=lambda: {},
            fetch_preview=lambda _client, key: _distinct_preview(key),
            fetch_playback_range=read_playback,
            prepare_annotations=prepare,
            structure_ports_factory=(lambda source: _model_effects(source, calls))
            if tier == "full"
            else None,
        ),
    )
    _, result = SmartPipeline(planner=planner).run_editorial_source(sources)
    return {clip.asset.id for clip in result.selected_clips}, calls


def test_full_refinement_reuses_gpu_captions_instead_of_recaptioning(tmp_path, caplog):
    first = datetime(2024, 2, 1, 12, tzinfo=UTC)
    sources = [photo(f"picture-{n:02}", at=first + timedelta(days=n)) for n in range(24)]
    for asset in sources:
        asset.is_favorite = True
    with caplog.at_level("INFO"):
        gpu, _ = _film(tmp_path, sources, tier="gpu")
    assert sum(r.getMessage() == "Refining the picked pictures" for r in caplog.records) == 1
    snapshots = list((tmp_path / "artifacts").glob("**/refinement/*/captions.private.json"))
    assert snapshots
    saved_captions = {
        key: text for path in snapshots for key, text in json.loads(path.read_text()).items()
    }
    assert gpu <= saved_captions.keys()
    assert all(saved_captions[asset] for asset in gpu)

    full, calls = _film(tmp_path, sources, tier="full")

    assert full == gpu
    assert [ids for producer, ids in calls if producer == "effects-tier"] == [("basic",), ("full",)]
    assert any(producer == "period-context" for producer, _ in calls)
    assert not any(producer == "captions" for producer, _ in calls)


@pytest.mark.parametrize("tier", ["basic", "gpu", "full"])
def test_banked_captions_do_not_change_the_initial_nas_draft(tmp_path, tier):
    first = datetime(2024, 2, 1, 12, tzinfo=UTC)
    sources = [photo(f"picture-{n:02}", at=first + timedelta(days=n)) for n in range(24)]
    for asset in sources:
        asset.is_favorite = True
    _film(tmp_path, sources, tier=tier)
    drafts = set((tmp_path / "artifacts").glob("**/nas-draft/plan.private.json"))
    assert len(drafts) == 1
    cold = json.loads(next(iter(drafts)).read_text())["carriers"]
    # Compare the same detector policy before and after captions are banked. GPU's
    # first draft includes Docling facts; NAS deliberately does not read those rows.
    _film(tmp_path, sources, tier="gpu")
    drafts = set((tmp_path / "artifacts").glob("**/nas-draft/plan.private.json"))

    _, calls = _film(tmp_path, sources, tier=tier)

    new_drafts = set((tmp_path / "artifacts").glob("**/nas-draft/plan.private.json")) - drafts
    assert len(new_drafts) == 1
    warm = json.loads(new_drafts.pop().read_text())["carriers"]
    assert [(c["asset_id"], c["line"]) for c in warm] == [(c["asset_id"], c["line"]) for c in cold]
    assert not any(producer == "captions" for producer, _ in calls)


def test_an_empty_nas_draft_does_not_request_refinement(tmp_path):
    from immich_memories.analysis.film.contract import StructurePlannerPorts
    from immich_memories.analysis.stories.rule_reader import NoModelJudge, RuleStructureReader
    from immich_memories.analysis.structure.planner import plan_structure
    from tests.test_editorial_duration_planner_integration import source

    captured = source(tmp_path, seconds=60, pictures=3)
    captured = replace(
        captured,
        annotations=dict.fromkeys(
            captured.assets, "2020-05-02 | A screenshot showing a dashboard."
        ),
    )

    # WHY: an expensive refinement request must never be made for an empty cut.
    def forbidden(*_):
        raise AssertionError("empty NAS draft requested refinement")

    result = plan_structure(
        captured,
        StructurePlannerPorts(
            judge=NoModelJudge(),
            rules=RuleStructureReader(captured),
            thumbnail_hash=lambda _: None,
            refine=forbidden,
        ),
    )

    assert result.plan["carriers"] == []


def test_gpu_captions_the_nas_selection_before_considering_changes(tmp_path):
    first = datetime(2024, 2, 1, 12, tzinfo=UTC)
    sources = [photo(f"picture-{n:02}", at=first + timedelta(days=n)) for n in range(24)]
    for asset in sources:
        asset.is_favorite = True
    draft, _ = _film(tmp_path / "nas", sources, tier="basic")
    assert 0 < len(draft) < len(sources)

    refined, calls = _film(tmp_path / "gpu", sources, tier="gpu")

    captioned = {asset_id for producer, ids in calls if producer == "captions" for asset_id in ids}
    assert captioned == draft
    assert refined == draft
    repeated, warm_calls = _film(tmp_path / "gpu", sources, tier="gpu")
    assert repeated == refined
    assert not any(producer == "captions" for producer, _ in warm_calls)


def test_a_refinement_replacement_is_captioned_before_it_enters_the_film(tmp_path):
    first = datetime(2024, 2, 1, 12, tzinfo=UTC)
    sources = [
        photo(f"picture-{day:02}-{member}", at=first + timedelta(days=day, seconds=member * 15))
        for day in range(24)
        for member in range(2)
    ]
    for asset in sources:
        asset.is_favorite = True
    draft, _ = _film(tmp_path / "nas", sources, tier="basic")
    held = min(draft)

    refined, calls = _film(
        tmp_path / "gpu",
        sources,
        tier="gpu",
        descriptions={held: "A photo of a passport on the table."},
    )

    assert held not in refined
    replacements = refined - draft
    assert replacements
    captioned = {asset_id for producer, ids in calls if producer == "captions" for asset_id in ids}
    assert replacements <= captioned

    reports = [
        json.loads(path.read_text())
        for path in sorted(
            (tmp_path / "gpu" / "artifacts").glob("**/refinement/*/preparation.private.json")
        )
    ]
    assert len(reports) >= 2
    assert set(reports[0]["requested_asset_ids"]) == draft
    assert {asset for report in reports for asset in report["requested_asset_ids"]} == captioned


@pytest.mark.parametrize("tier", ["basic", "gpu"])
def test_live_clip_detector_reads_follow_the_tier_and_draft_scope(tmp_path, tier):
    first = datetime(2024, 2, 1, 12, tzinfo=UTC)
    sources = [
        photo(f"picture-{n:02}", at=first + timedelta(days=n), live=f"clip-{n:02}")
        for n in range(24)
    ]
    for asset in sources:
        asset.is_favorite = True
    playback = set()

    selected, _ = _film(tmp_path / tier, sources, tier=tier, playback=playback)

    assert 0 < len(selected) < len(sources)
    expected = (
        {asset.live_photo_video_id for asset in sources if asset.id in selected}
        if tier == "gpu"
        else set()
    )
    assert playback == expected


@requires_ffmpeg
def test_fresh_video_frame_facts_are_applied_before_the_nas_cut_ships(tmp_path):
    from immich_memories.analysis.facts.clip_frames import clip_frames_fact
    from immich_memories.cache.embedding_cache import HeadFactStore
    from tests.conftest import make_clip
    from tests.test_playback_keyframes import encode

    first = datetime(2024, 2, 1, 12, tzinfo=UTC)
    sources = [
        make_clip(f"video-{n:02}", file_created_at=first + timedelta(days=n)).asset
        for n in range(24)
    ]
    content = encode(tmp_path / "clip.mp4", gop=30)

    def frames(kind):
        # WHY: the frame classifier is external; real acquisition and FFmpeg supply
        # its sampled frames, and the stored facts must affect the actual finished cut.
        def read(**kwargs):
            store = HeadFactStore(kwargs["store"])
            store.remember_facts(
                {asset_id: [clip_frames_fact([kind] * 8)] for asset_id in kwargs["frame_paths"]},
                encoder_key="test",
            )
            return {}

        return read

    baseline, _ = _film(
        tmp_path / "good",
        sources,
        tier="basic",
        playback_content=content,
        frame_reader=frames("people_moment"),
    )
    assert baseline

    rejected, _ = _film(
        tmp_path / "bad",
        sources,
        tier="basic",
        playback_content=content,
        frame_reader=frames("accidental_or_blurred_frame"),
    )

    assert not rejected


@pytest.mark.parametrize("tier", ["basic", "gpu", "full"])
def test_film_does_not_request_or_report_unused_motion(tmp_path, caplog, tier):
    from tests.conftest import make_clip

    first = datetime(2024, 2, 1, 12, tzinfo=UTC)
    sources = [
        make_clip(f"video-{n:02}", file_created_at=first + timedelta(days=n)).asset
        for n in range(24)
    ]
    for asset in sources:
        asset.is_favorite = True
    calls = []

    # WHY: represent the unavailable motion-description service at its provider boundary.
    def unavailable(**_kwargs):
        calls.append("motion")
        raise ConnectionError("motion server is down")

    selected, _ = _film(tmp_path, sources, tier=tier, motion_reader=unavailable)
    assert selected
    assert calls == []
    assert "motion unavailable" not in caplog.text.lower()
    reports = [
        json.loads(p.read_text())
        for p in (tmp_path / "artifacts").rglob("preparation.private.json")
    ]
    assert reports
    assert not any(any(k.startswith("motion:") for k in r["missing_by_producer"]) for r in reports)
