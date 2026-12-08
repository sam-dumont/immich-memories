"""A photos-only album keeps the cut's videos as stills, stacked on their videos (#3022)."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from immich_memories.api.immich import ImmichAPIError, ImmichNotFoundError
from immich_memories.api.models import Asset, AssetType
from immich_memories.operations.album_stills import STILLS_FILE, video_shots
from immich_memories.operations.cut_album import AlbumStepError, make_cut_album
from immich_memories.operations.storyboard import PLAN_FILE
from tests.immich_fakes import fake_immich_client
from tests.web_api_fixtures import PLAN, config_in, save_run

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs FFmpeg")

RUN = "20261208_090000_abcd"
# 18:45 by the lake in a UTC+2 summer: the instant is 16:45 UTC.
LAKE = Asset(
    id="lake-1",
    type=AssetType.VIDEO,
    fileCreatedAt=datetime(2024, 6, 21, 16, 45, tzinfo=UTC),
    fileModifiedAt=datetime(2024, 6, 21, 16, 45, tzinfo=UTC),
    updatedAt=datetime(2024, 6, 21, 16, 45, tzinfo=UTC),
    localDateTime=datetime(2024, 6, 21, 18, 45, tzinfo=UTC),
    originalFileName="IMG_0042.MOV",
)
_DATETIME_ORIGINAL, _OFFSET_TIME_ORIGINAL, _EXIF_IFD = 0x9003, 0x9011, 0x8769


@pytest.fixture(scope="module")
def lake_clip(tmp_path_factory) -> Path:
    """Red for 14 seconds, then blue for 6: which frame a still shows can be read off its colour."""
    clip = tmp_path_factory.mktemp("clip") / "lake.mp4"
    subprocess.run(  # noqa: S603 -- fixed argv, a test file
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=red:s=64x48:r=10:d=14",
            "-f", "lavfi", "-i", "color=blue:s=64x48:r=10:d=6",
            "-filter_complex", "[0][1]concat=n=2:v=1", "-pix_fmt", "yuv420p", str(clip),
        ],
        check=True,
    )  # fmt: skip
    return clip


def _cut(tmp_path, **run_fields):
    config = config_in(tmp_path)
    attempt = save_run(config, RUN, memory_type="monthly_highlights", **run_fields)
    return config, attempt


def _picture(asset_id: str, **fields) -> Asset:
    return Asset(**{**LAKE.model_dump(by_alias=True), "id": asset_id, "type": "IMAGE", **fields})


def _immich(lake_clip: Path, uploads: list[bytes]):
    # WHY: Immich is the external boundary. Reads answer what a real server holds; the
    # writes (upload, stack, album) are recorded, and each upload's file is kept to look at.
    client = fake_immich_client()
    client.get_albums.return_value = []
    client.create_album.return_value = "album-new"
    client.add_assets_to_album.side_effect = lambda _album, ids: [
        {"id": asset_id, "success": True} for asset_id in ids
    ]
    client.get_asset.side_effect = lambda asset_id: (
        LAKE if asset_id == "lake-1" else _picture(asset_id)
    )

    def download(_asset_id, output_path, **_kwargs):
        shutil.copyfile(lake_clip, output_path)
        return output_path

    def upload(path, *, captured_at=None):
        uploads.append(path.read_bytes())
        return f"still-{len(uploads)}"

    client.download_asset.side_effect = download
    client.upload_asset.side_effect = upload
    client.create_stack.return_value = "stack-1"
    return client


def _colour(upload: bytes) -> tuple[int, int, int]:
    with Image.open(io.BytesIO(upload)) as still:
        return still.convert("RGB").getpixel((32, 24))


def test_a_video_shot_shows_the_middle_of_the_stretch_the_film_plays(tmp_path):
    _, attempt = _cut(tmp_path)

    shots = video_shots(attempt, None)

    # The projection plays lake-1 from 12.5 s to 16.5 s.
    assert [(shot.video_id, shot.frame_seconds) for shot in shots] == [("lake-1", 14.5)]


def test_the_frame_the_film_holds_wins_and_a_trim_moves_the_still(tmp_path):
    _, attempt = _cut(tmp_path)
    held = {**PLAN["carriers"][0], "render_frame_seconds": 3.25}
    (attempt / PLAN_FILE).write_text(json.dumps({**PLAN, "carriers": [held, PLAN["carriers"][1]]}))

    assert [shot.frame_seconds for shot in video_shots(attempt, None)] == [3.25]
    (attempt / PLAN_FILE).write_text(json.dumps(PLAN))
    trimmed = {"interval_edits": [{"asset_id": "lake-1", "selected_interval": [2.0, 4.0]}]}
    assert [shot.frame_seconds for shot in video_shots(attempt, trimmed)] == [3.0]


def test_photos_only_puts_a_still_of_each_video_in_stacked_under_it(tmp_path, lake_clip):
    config, attempt = _cut(tmp_path)
    uploads: list[bytes] = []
    client = _immich(lake_clip, uploads)

    album = make_cut_album(config, RUN, photos_only=True, client=client)

    client.add_assets_to_album.assert_called_once_with("album-new", ["garden-1", "still-1"])
    client.create_stack.assert_called_once_with(["lake-1", "still-1"])
    assert (album.stills_made, album.stills_reused) == (1, 0)
    # 14.5 s into the clip: blue, the shot the film plays, not the red start of the video.
    red, green, blue = _colour(uploads[0])
    assert blue > 200 and red < 60 and green < 60
    captured = client.upload_asset.call_args.kwargs["captured_at"]
    assert captured.isoformat() == "2024-06-21T18:45:00+02:00"
    with Image.open(io.BytesIO(uploads[0])) as still:
        exif = still.getexif().get_ifd(_EXIF_IFD)
    assert (exif[_DATETIME_ORIGINAL], exif[_OFFSET_TIME_ORIGINAL]) == (
        "2024:06:21 18:45:00",
        "+02:00",
    )
    recorded = json.loads((attempt / STILLS_FILE).read_text())
    assert recorded == {RUN: {"lake-1": {"still": "still-1", "stacked": True}}}


def test_a_second_photos_only_album_reuses_the_still_and_its_stack(tmp_path, lake_clip):
    config, _ = _cut(tmp_path)
    client = _immich(lake_clip, [])
    make_cut_album(config, RUN, photos_only=True, client=client)
    client.get_albums.return_value = [{"id": "album-new"}]
    client.upload_asset.reset_mock()
    client.create_stack.reset_mock()

    again = make_cut_album(config, RUN, photos_only=True, client=client)

    client.upload_asset.assert_not_called()
    client.create_stack.assert_not_called()
    assert client.add_assets_to_album.call_args.args == ("album-new", ["garden-1", "still-1"])
    assert (again.stills_made, again.stills_reused) == (0, 1)


@pytest.mark.parametrize("gone", ["deleted", "trashed"])
def test_a_still_removed_in_immich_is_made_again(tmp_path, lake_clip, gone):
    config, attempt = _cut(tmp_path)
    (attempt / STILLS_FILE).write_text(
        json.dumps({RUN: {"lake-1": {"still": "still-old", "stacked": True}}})
    )
    client = _immich(lake_clip, [])
    if gone == "deleted":
        client.get_asset.side_effect = lambda asset_id: (
            LAKE if asset_id == "lake-1" else (_ for _ in ()).throw(ImmichNotFoundError("gone"))
        )
    else:
        trashed = _picture("still-old", isTrashed=True)
        client.get_asset.side_effect = lambda asset_id: LAKE if asset_id == "lake-1" else trashed

    album = make_cut_album(config, RUN, photos_only=True, client=client)

    assert client.add_assets_to_album.call_args.args[1] == ["garden-1", "still-1"]
    client.create_stack.assert_called_once_with(["lake-1", "still-1"])
    assert album.stills_made == 1


def test_the_default_album_takes_the_video_itself_and_uploads_nothing(tmp_path, lake_clip):
    config, _ = _cut(tmp_path)
    client = _immich(lake_clip, [])

    make_cut_album(config, RUN, photos_only=False, client=client)

    client.add_assets_to_album.assert_called_once_with("album-new", ["garden-1", "lake-1"])
    client.upload_asset.assert_not_called()
    client.create_stack.assert_not_called()


def test_a_cut_of_videos_alone_makes_a_photos_only_album_of_their_stills(tmp_path, lake_clip):
    config, attempt = _cut(tmp_path)
    (attempt / PLAN_FILE).write_text(json.dumps({**PLAN, "carriers": [PLAN["carriers"][0]]}))
    client = _immich(lake_clip, [])

    make_cut_album(config, RUN, photos_only=True, client=client)

    client.add_assets_to_album.assert_called_once_with("album-new", ["still-1"])


def test_a_key_that_may_not_stack_names_the_album_step_and_keeps_the_still(tmp_path, lake_clip):
    config, attempt = _cut(tmp_path)
    config.immich.url = "http://immich.internal.example:2283"
    config.immich.api_key = "secret-key-value"
    client = _immich(lake_clip, [])
    client.create_stack.side_effect = ImmichAPIError("Forbidden", status_code=403)

    with pytest.raises(AlbumStepError) as refused:
        make_cut_album(config, RUN, photos_only=True, client=client)

    message = str(refused.value)
    assert "album step" in message
    assert "stack.create" in message
    assert "immich.internal.example" not in message and "secret-key-value" not in message
    client.create_album.assert_not_called()
    # The still is kept on the run: trying again stacks it instead of uploading a second copy.
    assert json.loads((attempt / STILLS_FILE).read_text()) == {
        RUN: {"lake-1": {"still": "still-1", "stacked": False}}
    }
    client.create_stack.side_effect = None
    client.upload_asset.reset_mock()
    make_cut_album(config, RUN, photos_only=True, client=client)
    client.upload_asset.assert_not_called()
    client.create_stack.assert_called_with(["lake-1", "still-1"])


def test_a_still_immich_cannot_take_names_the_album_step_not_the_file(tmp_path, lake_clip):
    config, _ = _cut(tmp_path)
    client = _immich(lake_clip, [])
    client.upload_asset.side_effect = ValueError("Unsupported upload file suffix: /private/x.jpg")

    with pytest.raises(AlbumStepError) as refused:
        make_cut_album(config, RUN, photos_only=True, client=client)

    assert "album step" in str(refused.value)
    assert "/private" not in str(refused.value)
    client.create_album.assert_not_called()
