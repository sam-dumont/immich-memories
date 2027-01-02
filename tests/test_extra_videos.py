"""Short pieces of video beside a finished cut, from the measurements the library holds."""

import json
from dataclasses import replace
from datetime import timedelta

import pytest
import sqlalchemy as sa

from immich_memories.analysis.audience.shareability import FlagRow
from immich_memories.analysis.clips.bound_sample import source_metadata_digest
from immich_memories.analysis.clips.clip_facts import facts_producer
from immich_memories.analysis.structure.group_material import GroupMaterial
from immich_memories.api.models import AssetType, Person
from immich_memories.store.cut_measurements import PendingMeasurements
from tests.test_extra_pictures import forget_head, heads, library, on_a_nas, searched


def _clips(tmp_path, count=1):
    source = library(tmp_path, days=1, pictures=count + 1)
    source.config.effects.level = "light"
    shot, *clips = next(iter(source.moment_asset_ids.values()))
    for key in clips:
        asset = source.assets[key]
        asset.type = AssetType.VIDEO
        asset.duration_seconds = 6.0
    return source, [{"asset_id": shot, "kind": "still", "seconds": 4}], clips


def _bank(source, *clips, rise=8, motion=1, speech=(), heard=(0, 6)):
    settings = json.dumps(source.config.speech.model_dump(), sort_keys=True)
    with PendingMeasurements(source.store) as bank:
        for key in clips:
            bank.motion_residual(
                asset_id=key,
                source_digest=source_metadata_digest(source.assets[key]),
                producer=facts_producer(settings),
                measured={
                    "loudness": [[i / 2, -40 + (rise if i == 6 else 0)] for i in range(12)],
                    "activity": [[i / 2, motion if i == 6 else 1] for i in range(12)],
                    "speech": speech,
                    "heard": heard,
                },
            )


def test_a_knock_three_seconds_in_gives_one_piece_beside_the_shot(tmp_path):
    source, cut, (clip,) = _clips(tmp_path)
    source.assets[clip].is_favorite = True
    _bank(source, clip)

    found = searched(source, cut)
    (piece,) = found.videos
    assert piece.asset_id == clip and piece.starred and piece.sound
    assert piece.begins < piece.peak == 3 < piece.ends
    assert 0.6 <= piece.ends - piece.begins <= 2
    assert piece.taken == source.assets[clip].local_taken_at
    assert piece.after == 1 and piece.beside == cut[0]["asset_id"]
    assert GroupMaterial.from_record(json.loads(json.dumps(found.as_record()))).videos == (piece,)
    assert not found.without([clip]).videos


def test_a_video_passes_the_same_privacy_checks_and_the_video_audience_gate(tmp_path):
    source, cut, clips = _clips(tmp_path, 7)
    private, excluded, flagged, unread, missing, blurred, weak = clips
    source = replace(source, case=replace(source.case, excluded_person_ids=("excluded",)))
    heads(source, private, venue="bedroom")
    source.assets[excluded].people = [Person(id="excluded")]
    source.shareability_flags[flagged] = (FlagRow(flagged, "never_auto", "", "owner"),)
    forget_head(source, unread, "nsfw_marqo")
    source.annotations[missing] += " | frames=subject_often_missing"
    source.annotations[blurred] += " | SOFT (blurry)"
    source.annotations[weak] += " | DARK"
    _bank(source, *clips)

    found = searched(source, cut)
    assert [piece.asset_id for piece in found.videos] == [weak]


def test_a_shareable_film_honours_a_review_flag(tmp_path):
    source, cut, (held, clean) = _clips(tmp_path, 2)
    source = on_a_nas(source, audience="shareable")
    source.config.effects.level = "light"
    source.shareability_flags[held] = (FlagRow(held, "review", "", "owner"),)
    _bank(source, held, clean)
    assert [piece.asset_id for piece in searched(source, cut).videos] == [clean]


@pytest.mark.parametrize("speech", [((2.9, 3.2),), ((3.1, 3.4),), ((1, 2.98), (3.5, 5))])
def test_a_spoken_or_too_short_moment_stays_out(tmp_path, speech):
    source, cut, (clip,) = _clips(tmp_path)
    _bank(source, clip, speech=speech, motion=4)
    assert not searched(source, cut).videos


def test_the_piece_stops_at_words_on_either_side(tmp_path):
    source, cut, (clip,) = _clips(tmp_path)
    _bank(source, clip, speech=((1, 2.6), (3.7, 5)))
    (piece,) = searched(source, cut).videos
    assert 2.6 <= piece.begins < 3 < piece.ends <= 3.7
    assert piece.ends - piece.begins >= 0.6


def test_only_the_silent_clip_with_a_clear_movement_qualifies(tmp_path):
    source, cut, (still, moving, below, unheard, _absent) = _clips(tmp_path, 5)
    _bank(source, still, rise=0)
    _bank(source, moving, rise=0, motion=3)
    _bank(source, below, rise=7.9, motion=2.9)
    _bank(source, unheard, rise=0, motion=4, heard=(0, 2))
    (piece,) = searched(source, cut).videos
    assert piece.asset_id == moving and piece.peak == 3 and not piece.sound


def test_missing_speech_checks_or_a_broken_window_cannot_cost_other_extras(tmp_path):
    source, cut, (unknown, broken, spoken, safe) = _clips(tmp_path, 4)
    _bank(source, unknown, heard=None)
    _bank(source, broken, heard=(1,))
    _bank(source, spoken, safe)
    source = replace(source, speech_regions={spoken: ((2, 4),)})
    found = searched(source, cut)
    assert found.extras
    assert [piece.asset_id for piece in found.videos] == [safe]


def test_the_cut_and_extra_stills_stay_the_same(tmp_path):
    source, cut, (shown, member, left, outside) = _clips(tmp_path, 4)
    cut.append({"asset_id": shown, "kind": "video", "members": [member], "seconds": 3})
    before = json.loads(json.dumps(cut))
    source.assets[outside].file_created_at += timedelta(days=40)
    _bank(source, shown, member, left, outside)
    source.config.effects.level = "off"
    plain = searched(source, cut).as_record()
    source.config.effects.level = "light"
    record = searched(source, cut).as_record()
    assert cut == before
    assert plain["extras"] and "videos" not in plain
    assert [row["asset_id"] for row in record.pop("videos")] == [left]
    assert record == plain


def test_only_24_banked_windows_are_read_and_none_with_effects_off(tmp_path):
    source, cut, clips = _clips(tmp_path, 26)
    another_day, *_same_day, starred = clips
    source.assets[another_day].file_created_at += timedelta(days=1)
    source.assets[another_day].is_favorite = source.assets[starred].is_favorite = True
    _bank(source, *clips)
    reads = []

    def count(_conn, _cursor, statement, params, *_):
        if "motion_residuals" in statement:
            reads.extend(value for value in params if value in clips)

    sa.event.listen(source.store.engine, "before_cursor_execute", count)
    try:
        source.config.effects.level = "off"
        searched(source, cut)
        assert not reads
        source.config.effects.level = "light"
        found = searched(source, cut)
        assert len(reads) == 24
        assert starred in reads and another_day not in reads
        assert {piece.asset_id for piece in found.videos} == set(reads)
    finally:
        sa.event.remove(source.store.engine, "before_cursor_execute", count)


def test_an_old_record_has_no_extra_videos(tmp_path):
    source, cut, _ = _clips(tmp_path)
    record = searched(source, cut).as_record()
    assert "videos" not in record
    saved = GroupMaterial.from_record(record)
    assert saved.videos == ()
    assert saved.as_record() == record
