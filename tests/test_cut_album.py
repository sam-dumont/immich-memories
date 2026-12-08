"""A saved cut becomes an Immich album (#3011): what goes in, which album, and what it says."""

from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from immich_memories.api.immich import ImmichAPIError
from immich_memories.db import open_store
from immich_memories.operations.cut_album import AlbumStepError, album_asset_ids, make_cut_album
from immich_memories.operations.storyboard import PLAN_FILE
from immich_memories.tracking import RunDatabase
from tests.immich_fakes import fake_immich_client
from tests.web_api_fixtures import PLAN, config_in, save_run

RUN = "20261207_090000_abcd"
JUNE = {"date_range_start": date(2024, 6, 1), "date_range_end": date(2024, 6, 30)}
LIVE_BURST = {
    "asset_id": "live-2",
    "taken": "2024-06-14T09:00:00",
    "story_episode": "garden",
    "kind": "live-motion",
    "members": ["live-1", "live-2", "live-3"],
    "video_ids": ["live-1-motion", "live-2-motion", "live-3-motion"],
    "seconds": 3.0,
}


def _cut(tmp_path, *carriers, **run_fields):
    config = config_in(tmp_path)
    attempt = save_run(config, RUN, memory_type="monthly_highlights", **run_fields)
    if carriers:
        plan = {**PLAN, "carriers": [*PLAN["carriers"], *carriers]}
        (attempt / PLAN_FILE).write_text(json.dumps(plan))
    return config, attempt


def _immich(albums=(), new_id="album-new"):
    # WHY: Immich is the external boundary; creating and filling albums are its writes.
    client = fake_immich_client()
    client.get_albums.return_value = list(albums)
    client.create_album.return_value = new_id
    client.add_assets_to_album.side_effect = lambda _album, ids: [
        {"id": asset_id, "success": True} for asset_id in ids
    ]
    return client


def test_the_album_holds_the_cuts_pictures_in_the_order_they_were_taken(tmp_path):
    _, attempt = _cut(tmp_path, LIVE_BURST)

    # garden-1 (8 June), the burst (14 June), lake-1 (21 June, a video).
    assert album_asset_ids(attempt, None, photos_only=False) == [
        "garden-1",
        "live-1",
        "live-2",
        "live-3",
        "lake-1",
    ]


def test_photos_only_leaves_videos_out_and_keeps_a_live_photo_as_its_photos(tmp_path):
    _, attempt = _cut(tmp_path, LIVE_BURST)

    picked = album_asset_ids(attempt, None, photos_only=True)

    assert picked == ["garden-1", "live-1", "live-2", "live-3"]
    assert not any(asset_id.endswith("-motion") for asset_id in picked)


def test_a_film_reviewed_before_rendering_puts_in_what_it_plays(tmp_path):
    _, attempt = _cut(tmp_path)

    picked = album_asset_ids(attempt, {"removed_asset_ids": ["lake-1"]}, photos_only=False)

    assert picked == ["garden-1"]


def test_the_first_time_makes_an_album_named_after_the_film_and_keeps_its_id(tmp_path):
    config, _ = _cut(tmp_path, **JUNE)
    client = _immich()

    album = make_cut_album(config, RUN, photos_only=False, client=client)

    name, description = client.create_album.call_args.args
    assert name == "June 2024"
    # Model-written text is off by default, so the film has no summary to describe it with.
    assert description is None
    client.add_assets_to_album.assert_called_once_with("album-new", ["garden-1", "lake-1"])
    assert (album.album_id, album.name, album.created, album.added) == (
        "album-new",
        "June 2024",
        True,
        2,
    )
    saved = RunDatabase(open_store(config)).get_run(RUN)
    assert saved.immich_album_id == "album-new"


def test_the_films_summary_becomes_the_albums_description(tmp_path):
    story = {
        **PLAN["story"],
        "thesis": "Lunch outside, then two nights by the lake.",
        "thesis_locale": "en",
    }
    config, attempt = _cut(tmp_path)
    (attempt / PLAN_FILE).write_text(json.dumps({**PLAN, "story": story}))
    config.title_screens.llm_titles = True
    client = _immich()

    make_cut_album(config, RUN, photos_only=False, client=client)

    assert client.create_album.call_args.args[1] == "Lunch outside, then two nights by the lake."


def test_a_second_time_adds_to_the_runs_album_by_id_and_nothing_new_goes_in(tmp_path):
    config, _ = _cut(tmp_path, immich_album_id="album-kept")
    client = _immich(albums=[{"id": "album-kept", "albumName": "Whatever it is called now"}])
    client.add_assets_to_album.side_effect = lambda _album, ids: [
        {"id": asset_id, "success": False, "error": "duplicate"} for asset_id in ids
    ]

    album = make_cut_album(config, RUN, photos_only=False, client=client)

    client.create_album.assert_not_called()
    client.add_assets_to_album.assert_called_once_with("album-kept", ["garden-1", "lake-1"])
    assert (album.created, album.added, album.already_there) == (False, 0, 2)


def test_an_album_of_the_same_name_is_never_joined(tmp_path):
    config, _ = _cut(tmp_path, **JUNE)
    client = _immich(albums=[{"id": "album-of-their-own", "albumName": "June 2024"}])

    album = make_cut_album(config, RUN, photos_only=False, client=client)

    assert album.album_id == "album-new"
    assert all(
        call.args[0] != "album-of-their-own" for call in client.add_assets_to_album.mock_calls
    )


def test_a_create_that_answers_with_an_album_already_there_adds_nothing_to_it(tmp_path):
    config, _ = _cut(tmp_path)
    # A create retried after a lost answer looks its album up by name: here it found theirs.
    client = _immich(albums=[{"id": "album-of-their-own", "albumName": "June 2024"}])
    client.create_album.return_value = "album-of-their-own"

    with pytest.raises(AlbumStepError, match="album step"):
        make_cut_album(config, RUN, photos_only=False, client=client)

    client.add_assets_to_album.assert_not_called()
    assert RunDatabase(open_store(config)).get_run(RUN).immich_album_id is None


def test_an_album_removed_in_immich_is_made_again(tmp_path):
    config, _ = _cut(tmp_path, immich_album_id="album-deleted")
    client = _immich()

    album = make_cut_album(config, RUN, photos_only=False, client=client)

    assert (album.album_id, album.created) == ("album-new", True)
    assert RunDatabase(open_store(config)).get_run(RUN).immich_album_id == "album-new"


def test_an_uploaded_film_goes_in_next_to_its_pictures_but_not_with_photos_only(tmp_path):
    config, attempt = _cut(tmp_path, immich_asset_id="film-asset")
    # Photos alone: a video's still for a photos-only album is tests/test_album_stills.py's.
    (attempt / PLAN_FILE).write_text(json.dumps({**PLAN, "carriers": [PLAN["carriers"][1]]}))
    client = _immich()

    full = make_cut_album(config, RUN, photos_only=False, client=client)
    client.get_albums.return_value = [{"id": "album-new"}]
    photos = make_cut_album(config, RUN, photos_only=True, client=client)

    first, second = (call.args[1] for call in client.add_assets_to_album.mock_calls)
    assert first == ["garden-1", "film-asset"]
    assert second == ["garden-1"]
    assert (full.film_included, photos.film_included) == (True, False)


def test_an_album_marks_nothing_as_made_and_keeps_every_picture_free(tmp_path):
    config, _ = _cut(tmp_path, memory_key="monthly_highlights:2024-06")
    db = RunDatabase(open_store(config))
    made_before = db.get_generated_memory_keys()

    make_cut_album(config, RUN, photos_only=False, client=_immich())

    saved = db.get_run(RUN)
    assert (saved.status, saved.output_path) == ("completed", None)
    assert db.get_generated_memory_keys() == made_before


def test_pictures_immich_will_not_take_are_counted_not_hidden(tmp_path):
    config, _ = _cut(tmp_path)
    client = _immich()
    client.add_assets_to_album.side_effect = lambda _album, ids: [
        {"id": ids[0], "success": True},
        {"id": ids[1], "success": False, "error": "no_permission"},
    ]

    album = make_cut_album(config, RUN, photos_only=False, client=client)

    assert (album.added, album.refused) == (1, 1)


def test_a_cut_with_no_pictures_has_nothing_for_an_album(tmp_path):
    config, attempt = _cut(tmp_path)
    (attempt / PLAN_FILE).write_text(json.dumps({**PLAN, "carriers": []}))
    client = _immich()

    with pytest.raises(AlbumStepError, match="no pictures"):
        make_cut_album(config, RUN, photos_only=True, client=client)

    client.create_album.assert_not_called()


def test_an_unknown_run_and_a_run_without_a_cut_are_refused(tmp_path):
    config, _ = _cut(tmp_path)
    save_run(config, "20261207_100000_ffff", cut=False)

    with pytest.raises(AlbumStepError) as unknown:
        make_cut_album(config, "nope", photos_only=False, client=_immich())
    with pytest.raises(AlbumStepError, match="no cut"):
        make_cut_album(config, "20261207_100000_ffff", photos_only=False, client=_immich())

    assert unknown.value.status == 404


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (
            httpx.ConnectError("cannot reach http://immich.internal.example:2283/api"),
            "ConnectError",
        ),
        (
            ImmichAPIError("at http://immich.internal.example:2283 nope", status_code=500),
            "HTTP 500",
        ),
        (ImmichAPIError("Forbidden", status_code=403), "album.create"),
    ],
)
def test_an_immich_failure_names_the_album_step_and_never_the_server(tmp_path, error, said):
    config, _ = _cut(tmp_path)
    config.immich.url = "http://immich.internal.example:2283"
    config.immich.api_key = "secret-key-value"
    client = _immich()
    client.get_albums.side_effect = error

    with pytest.raises(AlbumStepError) as refused:
        make_cut_album(config, RUN, photos_only=False, client=client)

    message = str(refused.value)
    assert "album step" in message
    assert said in message
    assert "immich.internal.example" not in message
    assert "secret-key-value" not in message
