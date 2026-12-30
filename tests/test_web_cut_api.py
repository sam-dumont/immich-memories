"""The review workspace reads one cut: the order it plays, and every recorded reason for each shot."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from immich_memories.analysis.sources.snapshot import SNAPSHOT_NAME, source_payload
from immich_memories.api.models import Asset, AssetType
from immich_memories.config.loader import Config
from immich_memories.operations.storyboard import PLAN_FILE
from immich_memories.tracking.models import DeliveryStatus
from tests.conftest import make_asset
from tests.web_api_fixtures import api_client, config_in, save_run, selection_trace

RUN = "20260913_080000_ab12"


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return config_in(tmp_path)


@pytest.fixture
def client(config: Config) -> TestClient:
    return api_client(config)


def test_a_rules_only_cut_plays_in_capture_order_with_the_path_each_shot_took(client, config):
    save_run(config, RUN, trace=selection_trace())

    cut = client.get(f"/api/v1/runs/{RUN}/cut").json()

    assert cut["thesis"] == "A month that ends by the lake."
    assert cut["model_polish"] is False
    garden, lake = cut["shots"]
    assert (garden["asset_id"], garden["position"], garden["start"]) == ("garden-1", 1, 0.0)
    assert garden["reason"] == "the table still out"
    assert garden["story_title"] == "Lunch in the garden"
    # The same reading `runs why` prints: "kept at the picture review".
    assert garden["selection"]["kept_at"] == "the picture review"
    assert garden["selection"]["left_out_at"] is None
    assert garden["model"] is None
    assert lake["motion"] is True
    assert lake["source_interval"] == [12.5, 16.5]
    assert garden["source_interval"] is None


def test_a_polished_cut_carries_the_model_record_on_the_shot_it_explains(client, config):
    save_run(
        config,
        RUN,
        polish={
            "ran": True,
            "verdicts": {"old-lake": {"state": "weak", "named_by": 1, "why": "A repeated view"}},
            "slots": [
                {
                    "rule": "vote-weak",
                    "replacing": "old-lake",
                    "chosen": "lake-1",
                    "outcome": "seated",
                }
            ],
            "revoked_by_the_fit_check": [],
        },
    )

    cut = client.get(f"/api/v1/runs/{RUN}/cut").json()

    assert cut["model_polish"] is True
    lake = next(shot for shot in cut["shots"] if shot["asset_id"] == "lake-1")
    assert lake["model"]["replaced_asset_id"] == "old-lake"
    assert lake["model"]["model_reason"] == "A repeated view"
    assert lake["selection"] is None


def test_a_run_without_a_saved_cut_is_a_404(client, config):
    save_run(config, RUN, cut=False)

    assert client.get(f"/api/v1/runs/{RUN}/cut").status_code == 404
    assert client.get("/api/v1/runs/never-ran/cut").status_code == 404


def test_a_run_reads_its_record_and_hands_out_the_retained_child_output(client, config):
    from uuid import uuid4

    from immich_memories.operations.auto_output import output_log_path

    attempt_id = str(uuid4())
    save_run(
        config,
        RUN,
        cut=False,
        status="failed",
        source="auto",
        automation_attempt_id=attempt_id,
        warnings=["The provider stopped answering"],
    )
    log = output_log_path(config.cache.cache_path, attempt_id)
    log.parent.mkdir(parents=True)
    log.write_text("stdout:\nSelected 12 clips\n")

    run = client.get(f"/api/v1/runs/{RUN}").json()
    child = client.get(f"/api/v1/runs/{RUN}/child-output")

    assert (run["status"], run["source"], run["has_cut"]) == ("failed", "auto", False)
    assert run["warnings"] == ["The provider stopped answering"]
    assert run["delivery_status"] == "not_requested"
    assert run["child_output"] is True
    assert child.status_code == 200 and "Selected 12 clips" in child.text
    assert client.get("/api/v1/runs/nobody").status_code == 404


def test_a_hand_typed_attempt_id_has_no_child_output_instead_of_failing(client, config):
    save_run(config, RUN, cut=False, source="auto", automation_attempt_id="last-nights-run")

    assert client.get(f"/api/v1/runs/{RUN}").json()["child_output"] is False
    assert client.get(f"/api/v1/runs/{RUN}/child-output").status_code == 404


def test_a_delivered_run_whose_local_film_was_reclaimed_names_the_immich_asset(client, config):
    """The run page must never claim a film is playable once Immich holds the only copy."""
    save_run(
        config,
        RUN,
        cut=False,
        status="completed",
        # The reclaimed film's directory never exists in this test; the run row
        # keeps naming it, the same as after a real cleanup.
        output_path=str(config.output.output_path / f"memory_{RUN}" / "memory.mp4"),
        delivery_status=DeliveryStatus.DELIVERED,
        immich_asset_id="asset-delivered-42",
    )

    run = client.get(f"/api/v1/runs/{RUN}").json()
    film_response = client.get(f"/api/v1/runs/{RUN}/film")

    assert run["film"] is True
    assert run["film_available"] is False
    assert run["delivery_status"] == "delivered"
    assert run["immich_asset_id"] == "asset-delivered-42"
    assert film_response.status_code == 404
    assert "Immich" in film_response.json()["detail"]


def test_a_run_still_holding_its_film_reports_it_available(client, config, tmp_path):
    output_path = tmp_path / "memory.mp4"
    output_path.write_bytes(b"film")
    save_run(config, RUN, cut=False, status="completed", output_path=str(output_path))

    run = client.get(f"/api/v1/runs/{RUN}").json()

    assert run["film"] is True
    assert run["film_available"] is True


def test_a_shot_offers_the_rest_of_its_moment_with_what_became_of_each(client, config):
    save_run(config, RUN, trace=selection_trace())

    garden = client.get(f"/api/v1/runs/{RUN}/cut").json()["shots"][0]

    woods, other = garden["alternatives"]
    assert woods["asset_id"] == "woods-9"
    assert woods["facts"] == "photo, 2024-06-15"
    assert "a near duplicate of the path shot" in woods["fate"]
    assert other["asset_id"] == "garden-3"
    assert other["fate"] == "Not in this cut's pool"


def test_edits_save_as_revisions_and_a_refused_one_says_why(client, config):
    save_run(config, RUN)

    saved = client.post(f"/api/v1/runs/{RUN}/revisions", json={"removed": ["garden-1"]})
    refused = client.post(
        f"/api/v1/runs/{RUN}/revisions", json={"swaps": {"garden-1": "somebody-else"}}
    )
    history = client.get(f"/api/v1/runs/{RUN}/revisions").json()

    assert saved.status_code == 201
    assert saved.json()["number"] == 1 and saved.json()["removed"] == ["garden-1"]
    assert refused.status_code == 422
    assert "not another picture of that moment" in refused.json()["detail"]
    assert [revision["number"] for revision in history] == [1]


def _pool_of(attempt: Path, *assets: Asset) -> None:
    (attempt / SNAPSHOT_NAME).write_text(json.dumps(source_payload(list(assets)), default=str))


def test_a_revision_brings_its_additions_as_shots_the_editor_trims_and_nothing_else(client, config):
    """#2953: an added video had no range to trim, so it always played its default hold."""
    attempt = save_run(config, RUN)
    assert attempt is not None
    clip = make_asset("pond-4", file_created_at=datetime(2024, 6, 15, 9, tzinfo=UTC), duration=10.0)
    still = make_asset("woods-9", file_created_at=datetime(2024, 6, 12, 9, tzinfo=UTC))
    still = still.model_copy(update={"type": AssetType.IMAGE, "duration": None})
    unused = make_asset("shed-2", file_created_at=datetime(2024, 6, 10, 9, tzinfo=UTC))
    _pool_of(attempt, clip, still, unused)

    saved = client.post(
        f"/api/v1/runs/{RUN}/revisions",
        json={"added": ["pond-4", "woods-9"], "segments": {"pond-4": [2.0, 9.5]}},
    )
    listed = client.get(f"/api/v1/runs/{RUN}/revisions").json()

    assert saved.status_code == 201
    assert saved.json()["segments"] == {"pond-4": [2.0, 9.5]}
    for revision in (saved.json(), listed[0]):
        woods, pond = revision["additions"]
        # Capture order, each with the hold the renderer gives an addition by default: the
        # cut's own moving shot (4 s) for the video, its own still (4 s) for the photo.
        assert (woods["asset_id"], pond["asset_id"]) == ("woods-9", "pond-4")
        assert (pond["motion"], pond["source_interval"], pond["recorded_seconds"]) == (
            True,
            [0.0, 4.0],
            4.0,
        )
        assert (woods["motion"], woods["source_interval"], woods["seconds"]) == (False, None, 4.0)
        assert pond["taken"].startswith("2024-06-15") and pond["day"] == pond["taken"][:10]
    # Only what a revision adds: the rest of the pool stays on the Pool page.
    cut = client.get(f"/api/v1/runs/{RUN}/cut").json()
    assert "shed-2" not in json.dumps(listed) + json.dumps(cut)


def test_a_revision_without_additions_reads_no_pool(client, config):
    save_run(config, RUN)

    saved = client.post(f"/api/v1/runs/{RUN}/revisions", json={"removed": ["garden-1"]})

    assert saved.json()["additions"] == []
    assert client.get(f"/api/v1/runs/{RUN}/revisions").json()[0]["additions"] == []


def test_the_story_view_orders_stories_by_weight_and_lists_what_carries_each(client, config):
    from tests.web_api_fixtures import PLAN

    attempt = save_run(config, RUN)
    plan = json.loads(json.dumps(PLAN))
    plan["story"]["episodes"][0].update(weight="minor", purpose="the everyday", granted=2)
    plan["story"]["episodes"][1].update(weight="dominant", purpose="the trip")
    (attempt / "plan.private.json").write_text(json.dumps(plan))
    (attempt / "preparation.private.json").write_text(json.dumps({"tier": "no_captions"}))

    story = client.get(f"/api/v1/runs/{RUN}/story").json()

    assert story["thesis"] == "A month that ends by the lake."
    assert "classified, not read" in story["preparation"]
    lake, garden = story["stories"]
    assert (lake["title"], lake["weight"], lake["granted"]) == (
        "Two nights by the lake",
        "dominant",
        1,
    )
    assert [c["asset_id"] for c in lake["carriers"]] == ["lake-1"]
    assert lake["carriers"][0]["motion"] is True
    assert garden["carriers"][0]["reason"] == "the table still out"
    assert (garden["weight"], garden["granted"]) == ("minor", 2)


def test_a_run_without_a_plan_has_no_story(client, config):
    save_run(config, RUN, cut=False)

    assert client.get(f"/api/v1/runs/{RUN}/story").status_code == 404


def test_refinement_captions_are_read_from_every_round_of_the_saved_cut(client, config):
    attempt = save_run(config, RUN)
    (attempt / "preparation.private.json").write_text(json.dumps({"tier": "no_captions"}))
    for number, asset, description in (
        (1, "garden-1", "People eat at a table outside."),
        (2, "lake-1", "A tent stands beside the lake."),
    ):
        directory = attempt / "refinement" / f"{number:04}"
        directory.mkdir(parents=True)
        (directory / "preparation.private.json").write_text(
            json.dumps(
                {
                    "tier": "full",
                    "requested_asset_ids": [asset],
                    "caption_provenance": {
                        "origins": [{"status": "unknown", "assets": 1}],
                        "by_asset": {},
                    },
                }
            )
        )
        (directory / "captions.private.json").write_text(json.dumps({asset: description}))

    cut = client.get(f"/api/v1/runs/{RUN}/cut").json()
    assert cut["model_polish"] is False
    assert cut["captions_read"] is True
    assert [shot["caption"] for shot in cut["shots"]] == [
        "People eat at a table outside.",
        "A tent stands beside the lake.",
    ]


def test_older_refinement_records_prove_caption_reads_without_inventing_text(client, config):
    attempt = save_run(config, RUN)
    directory = attempt / "refinement" / "0001"
    directory.mkdir(parents=True)
    (directory / "preparation.private.json").write_text(
        json.dumps(
            {
                "tier": "full",
                "requested_asset_ids": ["garden-1"],
                "caption_provenance": {
                    "origins": [{"status": "unknown", "assets": 1}],
                    "by_asset": {},
                },
            }
        )
    )
    cut = client.get(f"/api/v1/runs/{RUN}/cut").json()
    assert cut["captions_read"] is True
    assert all(shot["caption"] == "" for shot in cut["shots"])


def test_a_shot_names_the_ones_on_its_screen_so_the_page_can_count_them_once(client, config):
    attempt = save_run(config, RUN, trace=selection_trace())
    plan_file = attempt / PLAN_FILE
    plan = json.loads(plan_file.read_text())
    for row in plan["carriers"]:
        row["slot"] = [carrier["asset_id"] for carrier in plan["carriers"]]
    plan_file.write_text(json.dumps(plan))

    garden, lake = client.get(f"/api/v1/runs/{RUN}/cut").json()["shots"]

    assert (garden["shared_with"], lake["shared_with"]) == (["lake-1"], ["garden-1"])
