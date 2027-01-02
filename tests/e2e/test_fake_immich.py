"""Contract tests for the hermetic Immich v3 service."""

from __future__ import annotations

import json
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime
from itertools import combinations
from pathlib import Path
from typing import Any

import httpx
import pytest

from immich_memories.analysis.corpus.duplicate_hashing import (
    compute_thumbnail_hash,
    hamming_distance,
)
from immich_memories.api.compatibility import ResolvedApiVersion
from immich_memories.api.generated_asset_tags import GENERATED_MEMORY_TAG
from immich_memories.api.immich import ImmichAuthError, SyncImmichClient
from immich_memories.api.models import Asset, AssetType
from immich_memories.generate_clips import assets_to_clips
from immich_memories.shot_lengths import MIN_MOTION_SECONDS
from immich_memories.timeperiod import calendar_year
from tests.e2e import fake_immich
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import BY_ID, CAST, LIBRARY, LIBRARY_DIR, MONTH, PARTNER_PICTURES, YEAR

pytestmark = pytest.mark.e2e

_VIDEO_IDS = [p.asset_id for p in LIBRARY if p.is_video]
_PHOTO_IDS = [p.asset_id for p in LIBRARY if not p.is_video]
_VIDEO_SECONDS = [p.seconds for p in LIBRARY if p.is_video]
# Each Live Photo's clip: hidden from the timeline, and returned by v3's default metadata search.
_LIVE_CLIP_IDS = {p.live_video_id for p in LIBRARY if p.live_video_id}


def _on_timeline(assets: list[Asset]) -> list[Asset]:
    return [asset for asset in assets if asset.visibility == "timeline"]


_MONTH_START = date(YEAR, MONTH, 1)
_MONTH_END = date(YEAR, MONTH, 31)
_BUCKET = f"{YEAR}-{MONTH:02d}-01"


def _bucket_assets(server: FakeImmichServer, **params: str) -> list[Asset]:
    """One month bucket's assets, read straight off the fake's timeline endpoint."""
    response = httpx.get(
        f"{server.base_url}/api/timeline/bucket",
        params={"timeBucket": _BUCKET, **params},
        headers={"x-api-key": server.api_key},
    )
    response.raise_for_status()
    return [Asset(**row) for row in response.json()]


def _probe_video(path: Path) -> dict:
    result = subprocess.run(  # noqa: S603
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_name,codec_type,width,height,pix_fmt,color_transfer",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def _probe_image(path: Path) -> dict:
    result = subprocess.run(  # noqa: S603
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_name,codec_type,width,height",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def _upload_to_fake(server: FakeImmichServer, index: int) -> str:
    with server.source_video.open("rb") as source:
        response = httpx.post(
            f"{server.base_url}/api/assets",
            headers={"x-api-key": server.api_key},
            data={
                "filename": f"memory-{index}.mp4",
                "fileCreatedAt": f"{_MONTH_START}T12:00:00.000Z",
                "fileModifiedAt": f"{_MONTH_START}T12:00:00.000Z",
            },
            files={"assetData": (f"memory-{index}.mp4", source, "video/mp4")},
        )
    response.raise_for_status()
    return response.json()["id"]


def test_auto_client_detects_immich_v3_1(fake_immich_server) -> None:
    """The real client resolves the fake's advertised v3 server version."""
    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="auto",
    ) as client:
        assert client.get_server_info().version_string == "3.1.0"
        assert client.get_api_version() is ResolvedApiVersion.V3


def test_current_user_uses_api_key_authentication(fake_immich_server) -> None:
    """The real client authenticates and receives the deterministic test user."""
    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="auto",
    ) as client:
        user = client.get_current_user()

    assert user.id == "fake-user"
    assert user.email == "fake@example.test"
    assert user.name == "Fake Immich User"


def test_step1_connection_chain_returns_user_people_and_available_years(
    fake_immich_server,
) -> None:
    """The real Step 1 connection call chain completes against the fake."""
    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="auto",
    ) as client:
        user = client.get_current_user()
        people = client.get_all_people()
        years = client.get_available_years()

    assert user.name == "Fake Immich User"
    assert [(person.id, person.name, person.is_hidden) for person in people] == [
        (f"person-{name.lower()}", name, False) for name in CAST
    ]
    assert years == [YEAR]


def test_wrong_api_key_is_rejected(fake_immich_server) -> None:
    """The fake catches browser tests that forgot or corrupted the API key."""
    # WHY: nothing is replaced here — the real client speaks to the in-process fake Immich.
    with (
        SyncImmichClient(fake_immich_server.base_url, "wrong-key", api_version="v3") as client,
        pytest.raises(ImmichAuthError, match="Invalid API key"),
    ):
        client.get_current_user()


def test_monthly_timeline_contains_every_synthetic_moment(fake_immich_server) -> None:
    """Timeline discovery exposes the fake's complete deterministic inventory."""
    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="v3",
    ) as client:
        buckets = client.get_time_buckets()
    assets = _bucket_assets(fake_immich_server)

    # One month holds the whole library, named by its first day as Immich names it.
    assert [(bucket.time_bucket, bucket.count) for bucket in buckets] == [
        (_BUCKET, len(LIBRARY)),
    ]
    assert [asset.id for asset in assets if asset.type is AssetType.VIDEO] == _VIDEO_IDS
    assert [asset.id for asset in assets if asset.type is AssetType.IMAGE] == _PHOTO_IDS


def test_the_timeline_refuses_a_media_type_it_does_not_define(fake_immich_server) -> None:
    """Immich's timeline has no `type`: real Immich drops it silently, the fake refuses it."""
    response = httpx.get(
        f"{fake_immich_server.base_url}/api/timeline/buckets",
        params={"type": "VIDEO"},
        headers={"x-api-key": fake_immich_server.api_key},
    )
    refused = list(fake_immich_server.refused)
    fake_immich_server.refused.clear()

    assert response.status_code == 400
    assert refused == ["GET /api/timeline/buckets: type is not a parameter Immich defines"]


def _every_page(client: SyncImmichClient, **filters: Any) -> list[Asset]:
    """Every page of a search, oldest first: Immich answers a page at a time, newest first."""
    found, page = [], 1
    while True:
        result = client.search_metadata(page=page, size=1000, **filters)
        found += result.all_assets
        if not result.next_page:
            return sorted(found, key=lambda asset: (asset.file_created_at, asset.id))
        page += 1


def test_metadata_search_filters_the_video_and_photo_inventories(fake_immich_server) -> None:
    """The real search client receives exactly the requested media type."""
    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="v3",
    ) as client:
        month = {"taken_after": _MONTH_START, "taken_before": _MONTH_END}
        videos = _every_page(client, asset_type=AssetType.VIDEO, **month)
        photos = _every_page(client, asset_type=AssetType.IMAGE, **month)
        everything = _every_page(client)

    # v3 returns the hidden Live clips unasked; the app leaves them out itself (source_filter).
    assert len(_on_timeline(everything)) == len(LIBRARY)
    assert {asset.id for asset in everything if asset.visibility == "hidden"} == _LIVE_CLIP_IDS
    videos = _on_timeline(videos)
    assert [asset.id for asset in videos] == _VIDEO_IDS
    assert [asset.duration_seconds for asset in videos] == _VIDEO_SECONDS
    assert [asset.id for asset in photos] == _PHOTO_IDS
    assert [asset.duration_seconds for asset in photos] == [None] * len(_PHOTO_IDS)


def test_metadata_search_narrows_to_the_named_faces(fake_immich_server) -> None:
    """A person filter is a server-side narrowing, the way Immich answers it."""
    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="v3",
    ) as client:
        kit = client.search_metadata(person_ids=["person-kit"]).all_assets
        both = client.search_metadata(person_ids=["person-kit", "person-robin"]).all_assets

    assert {asset.id for asset in kit} == {p.asset_id for p in LIBRARY if "Kit" in p.people}
    assert {asset.id for asset in both} == {
        p.asset_id for p in LIBRARY if {"Kit", "Robin"} <= set(p.people)
    }
    assert 0 < len(both) < len(kit) < len(LIBRARY)


def test_search_statistics_counts_what_the_metadata_search_would_return(
    fake_immich_server,
) -> None:
    """The count honours every person (AND) and the taken-at window, and returns no assets."""
    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="v3",
    ) as client:
        kit = client.count_assets_with_people(["person-kit"])
        both = client.count_assets_with_people(["person-kit", "person-robin"])
        in_the_distant_past = client.count_assets_with_people(
            ["person-kit"], taken_before=datetime(1990, 1, 1)
        )

    assert kit == sum("Kit" in p.people for p in LIBRARY)
    assert both == sum({"Kit", "Robin"} <= set(p.people) for p in LIBRARY)
    assert in_the_distant_past == 0


def test_search_uses_v3_millisecond_duration_on_the_wire(fake_immich_server) -> None:
    """The fake rejects accidental regression to Immich v2 duration strings."""
    response = httpx.post(
        f"{fake_immich_server.base_url}/api/search/metadata",
        headers={"x-api-key": fake_immich_server.api_key},
        json={
            "type": "VIDEO",
            "takenAfter": f"{_MONTH_START}T00:00:00.000Z",
            "takenBefore": f"{_MONTH_END}T23:59:59.999Z",
        },
    )

    response.raise_for_status()
    durations = [
        asset["duration"]
        for asset in response.json()["assets"]["items"]
        if asset.get("visibility") != "hidden"
    ]
    assert durations == [int(seconds * 1000) for seconds in _VIDEO_SECONDS]
    assert all(type(duration) is int for duration in durations)


def test_the_generate_clip_conversion_keeps_every_fake_video(fake_immich_server) -> None:
    """The fake videos all become clips the way `generate` converts them, each long enough to cut."""
    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="v3",
    ) as client:
        assets = client.get_videos_for_date_range(calendar_year(YEAR))

    clips = assets_to_clips(_on_timeline(assets), min_duration=0.0)

    assert [clip.asset.id for clip in clips] == _VIDEO_IDS
    assert all(clip.duration_seconds >= MIN_MOTION_SECONDS for clip in clips)


def test_original_and_playback_downloads_are_valid_h264_sdr_media(
    fake_immich_server,
    tmp_path: Path,
) -> None:
    """Both real download paths yield the library's own phone clip, probeable as recorded."""
    assert fake_immich_server.source_video.is_relative_to(LIBRARY_DIR)
    clip = BY_ID[_VIDEO_IDS[0]]

    original_path = tmp_path / "original.mp4"
    playback_path = tmp_path / "playback.mp4"
    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="v3",
    ) as client:
        client.download_asset(_VIDEO_IDS[0], original_path)
        playback_path.write_bytes(client.get_video_playback(_VIDEO_IDS[0]))

    for path in (original_path, playback_path):
        probe = _probe_video(path)
        streams = {stream["codec_type"]: stream for stream in probe["streams"]}
        assert streams["video"] == {
            "codec_name": "h264",
            "codec_type": "video",
            "width": clip.width,
            "height": clip.height,
            "pix_fmt": "yuv420p",
            "color_transfer": "bt709",
        }
        assert streams["audio"]["codec_name"] == "aac"
        assert float(probe["format"]["duration"]) == pytest.approx(_VIDEO_SECONDS[0], abs=0.1)


def test_photo_originals_are_the_library_jpegs_at_their_own_size(
    fake_immich_server, tmp_path: Path
) -> None:
    """Every fake photo downloads as the library's JPEG, at the size its asset advertises.

    The library file itself, except where the service renders a variant: the HDR photo with
    its gain map, and the edited render of a photo edited in Immich's editor.
    """
    # Both accounts' photos, and the edited render of each photo edited in Immich's editor.
    served = [p for p in (*LIBRARY, *PARTNER_PICTURES) if not p.is_video]
    edits = [p.asset_id + fake_immich.EDITED for p in served if p.edited]
    assert set(fake_immich_server.photo_paths) == {p.asset_id for p in served} | set(edits)
    assert all(
        path.is_relative_to(fake_immich_server.root) or path.is_relative_to(LIBRARY_DIR)
        for path in fake_immich_server.photo_paths.values()
    )

    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="v3",
    ) as client:
        downloaded = {
            picture: client.download_asset(picture.asset_id, tmp_path / f"{picture.asset_id}.jpg")
            for picture in LIBRARY
            if not picture.is_video
        }

    for picture, path in downloaded.items():
        width, height = picture.width, picture.height
        assert _probe_image(path)["streams"] == [
            {"codec_name": "mjpeg", "codec_type": "video", "width": width, "height": height}
        ]


def test_every_asset_thumbnail_shows_its_own_scene(fake_immich_server) -> None:
    """One preview served for every asset made Phase 1 collapse the pool (#525)."""
    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="v3",
    ) as client:
        hashes = {
            asset_id: compute_thumbnail_hash(client.get_asset_thumbnail(asset_id, size="preview"))
            for asset_id in _VIDEO_IDS + _PHOTO_IDS
        }

    # The editor's duplicate gate: a thumbnail pair within 8 hash bits reads as one scene.
    # The library carries near-duplicate frames on purpose (the phone's second shot of
    # the same moment), so a few close pairs are expected; one preview shared by all
    # assets, the #525 regression, would collapse every pair to zero.
    threshold = 8
    distances = {
        (left, right): hamming_distance(hashes[left], hashes[right])
        for left, right in combinations(sorted(hashes), 2)
    }
    assert all(hashes.values())
    # A real library hashes some previews alike: an hour of ferry wake is sea and sky, and
    # the Live Photo stills are drawn from library pictures. One preview served for every
    # asset (#525) puts them all on one hash and every pair at zero; a real library does not.
    shared = Counter(hashes.values()).most_common(1)[0][1]
    assert shared < 0.10 * len(hashes), f"{shared} assets share one preview"
    assert len(set(hashes.values())) >= 0.80 * len(hashes), "previews collapse onto a few hashes"
    # Real photographs share a shape (sky above, ground below): about 7% of this library's
    # pairs sit within the threshold.
    close = sum(1 for d in distances.values() if d <= threshold)
    assert close < 0.25 * len(distances), f"{close} of {len(distances)} preview pairs look alike"


def test_real_auto_client_uploads_and_fake_records_v3_multipart(fake_immich_server) -> None:
    """A real v3 upload is accepted and retained for launch-smoke assertions."""
    # The session's service may hold uploads from tests that ran before this one.
    before = len(fake_immich_server.uploads)
    with SyncImmichClient(
        fake_immich_server.base_url,
        fake_immich_server.api_key,
        api_version="auto",
    ) as client:
        asset_id = client.upload_asset(fake_immich_server.source_video)

    assert asset_id == f"uploaded-{before + 1}"
    assert len(fake_immich_server.uploads) == before + 1
    upload = fake_immich_server.uploads[before]
    assert set(upload.fields) == {"filename", "fileCreatedAt", "fileModifiedAt"}
    source_name = fake_immich_server.source_video.name
    assert upload.fields["filename"] == source_name
    assert upload.filename == source_name
    assert upload.content_type == "video/mp4"
    assert upload.data == fake_immich_server.source_video.read_bytes()


def test_concurrent_uploads_receive_unique_ids_and_are_all_recorded(tmp_path: Path) -> None:
    """Concurrent handler threads allocate one unique ID per recorded upload."""
    server = FakeImmichServer.start(tmp_path / "concurrent", upload_commit_delay=0.02)
    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            asset_ids = list(pool.map(lambda index: _upload_to_fake(server, index), range(6)))
    finally:
        server.close()

    assert set(asset_ids) == {f"uploaded-{index}" for index in range(1, 7)}
    assert len(server.uploads) == 6
    assert len({upload.filename for upload in server.uploads}) == 6


@pytest.mark.parametrize("v2_field", ["deviceAssetId", "deviceId"])
def test_v3_upload_rejects_each_v2_device_field(fake_immich_server, v2_field: str) -> None:
    """Each removed v2 identity field makes the v3 multipart request invalid."""
    upload_count = len(fake_immich_server.uploads)
    with fake_immich_server.source_video.open("rb") as source:
        response = httpx.post(
            f"{fake_immich_server.base_url}/api/assets",
            headers={"x-api-key": fake_immich_server.api_key},
            data={
                "filename": "memory.mp4",
                "fileCreatedAt": f"{_MONTH_START}T12:00:00.000Z",
                "fileModifiedAt": f"{_MONTH_START}T12:00:00.000Z",
                v2_field: "removed-in-v3",
            },
            files={"assetData": ("memory.mp4", source, "video/mp4")},
        )

    assert response.status_code == 400
    assert response.json() == {"message": f"v3 upload rejects {v2_field}"}
    assert len(fake_immich_server.uploads) == upload_count


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_unexpected_method_endpoint_pairs_return_json_diagnostics(
    fake_immich_server,
    method: str,
) -> None:
    """Unimplemented smoke traffic fails loudly with its exact request pair."""
    response = httpx.request(
        method,
        f"{fake_immich_server.base_url}/api/not-implemented",
        headers={"x-api-key": fake_immich_server.api_key},
    )

    assert response.status_code == 500
    assert response.json() == {
        "error": "unexpected fake Immich request",
        "method": method,
        "path": "/api/not-implemented",
    }


def test_the_library_can_be_served_on_every_interface(tmp_path: Path) -> None:
    """The setup matrix serves this library to a NAS and a cluster over the LAN.

    Binding a wildcard is the whole change. It is asserted here rather than in
    the matrix tests because the contract belongs to this service: an address it
    hands back must be one a caller can fetch, and every asset URL it serves must
    stay relative so the host it was reached on is the host the client keeps using.
    """
    server = FakeImmichServer.start(tmp_path / "lan", host="0.0.0.0", port=0)  # noqa: S104
    try:
        assert server.base_url.startswith("http://127.0.0.1:")
        assert server.listening_host == "0.0.0.0", "a loopback bind never reaches the NAS"  # noqa: S104

        version = httpx.get(
            f"{server.base_url}/api/server/version", headers={"x-api-key": server.api_key}
        )
        assert version.status_code == 200
        thumbnail = httpx.get(
            f"{server.base_url}/api/assets/{_PHOTO_IDS[0]}/thumbnail",
            headers={"x-api-key": server.api_key},
        )
        assert thumbnail.status_code == 200
    finally:
        server.close()


def test_serving_the_same_root_twice_reuses_its_media_directory(
    monkeypatch, tmp_path: Path
) -> None:
    """The setup matrix runs one lane per invocation into the same output directory.

    The second invocation serves the same library out of the same root, and used
    to die on `thumbnails/` already existing before it had bound anything.
    """
    # WHY: replaces the ffmpeg renders. This is about the directory the service
    # lays out, and rendering the whole library twice buys the assertion nothing.
    monkeypatch.setattr(fake_immich, "_ffmpeg", lambda *_args: None)
    # The HDR photo's gain map is added to the JPEG FFmpeg would have rendered.
    monkeypatch.setattr(fake_immich, "_add_gain_map", lambda _photo: None)
    root = tmp_path / "served-twice"

    for _ in range(2):
        server = FakeImmichServer.start(root)
        server.close()

    assert (root / "media" / "thumbnails").is_dir()


def test_source_discovery_can_exclude_generated_films(fake_immich_server):
    with SyncImmichClient(
        base_url=fake_immich_server.base_url,
        api_key=fake_immich_server.api_key,
        api_version="auto",
    ) as client:
        assert client.generated_asset_ids() == frozenset()


def test_a_service_on_borrowed_media_starts_empty_and_answers_tag_searches(
    fake_immich_server, tmp_path: Path
):
    """A second service on the first one's media holds none of its uploads or tags.

    Its tag search answers what Immich does: only the assets under the tag. Ignoring
    `tagIds` would make every library picture one of the app's own films.
    """
    server = FakeImmichServer.start(tmp_path / "own", media_of=fake_immich_server)
    try:
        with SyncImmichClient(server.base_url, server.api_key, api_version="auto") as client:
            untagged = client.generated_asset_ids()
            asset_id = client.upload_asset(server.source_video)
        headers = {"x-api-key": server.api_key}
        tags = httpx.put(
            f"{server.base_url}/api/tags", json={"tags": [GENERATED_MEMORY_TAG]}, headers=headers
        ).json()
        httpx.put(
            f"{server.base_url}/api/tags/{tags[0]['id']}/assets",
            json={"ids": [asset_id]},
            headers=headers,
        )
        found = httpx.post(
            f"{server.base_url}/api/search/metadata",
            json={"tagIds": [tags[0]["id"]], "size": 250, "page": 1},
            headers=headers,
        ).json()["assets"]["items"]
    finally:
        server.close()

    assert server.photo_paths == fake_immich_server.photo_paths
    assert untagged == frozenset()
    assert asset_id == "uploaded-1"
    assert [asset["id"] for asset in found] == [asset_id]
    assert server.refused == []


def test_the_edited_picture_answers_its_edit_and_others_none(fake_immich_server) -> None:
    """GET /assets/{id}/edits, which keys a prepared edited photo (#2479)."""
    edited = next(p for p in BY_ID.values() if p.edited)
    plain = next(p for p in BY_ID.values() if not p.edited)
    with SyncImmichClient(
        fake_immich_server.base_url, fake_immich_server.api_key, api_version="v3"
    ) as client:
        [edit] = client.get_asset_edits(edited.asset_id)
        assert {"action": edit["action"], "parameters": edit["parameters"]} == (
            fake_immich.IMMICH_EDIT
        )
        assert client.get_asset_edits(plain.asset_id) == []


def test_a_held_copy_of_an_edited_picture_serves_the_mirror_and_its_preview(
    fake_immich_server, tmp_path
):
    from tests.integration.features.film_probe import warm_side

    source = next(p for p in LIBRARY if p.edited)
    first = replace(source, asset_id="held-first", source_id=source.asset_id)
    copy = replace(first, asset_id="held-copy", source_id=first.asset_id)
    server = FakeImmichServer.start(tmp_path, media_of=fake_immich_server, held=(first, copy))
    try:
        with httpx.Client(
            base_url=server.base_url, headers={"x-api-key": server.api_key}
        ) as client:
            url = f"/api/assets/{copy.asset_id}"
            edited = client.get(f"{url}/original?edited=true").raise_for_status().content
            preview = client.get(f"{url}/thumbnail?edited=true").raise_for_status().content
        shown = tmp_path / "edited.jpg"
        shown.write_bytes(edited)
        assert warm_side(shown) * warm_side(server.original(copy.asset_id)) < 0
        assert preview == edited
    finally:
        server.close()
