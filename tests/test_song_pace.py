"""A song's quiet parts and choruses change the holds, keeping the same film."""

from dataclasses import replace
from pathlib import Path

from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.beat_cuts import join_frames, on_the_beat
from immich_memories.processing.song_cues import SongCues
from immich_memories.processing.unit_moments import UnitMoments

FPS = 30
BEAT = 15
BEATS = tuple(i * 0.5 for i in range(240))
QUIET = ((20.0, 28.0),)
CHORUS = ((40.0, 60.0),)


def _photos() -> list[AssemblyClip]:
    return [
        AssemblyClip(Path("photo.mp4"), 3.1, is_photo=True, asset_id=f"p{i}") for i in range(31)
    ]


def _holds(clips, cues=SongCues(), *, join="cut") -> list[int]:
    moved = on_the_beat(clips, [join] * (len(clips) - 1), FPS, 15, BEATS, 0.5, cues=cues)
    assert [clip.asset_id for clip in moved] == [clip.asset_id for clip in clips]
    return [int(clip.duration * FPS) for clip in moved]


def test_photos_in_a_quiet_stretch_take_two_beats_from_evenly_spaced_photos():
    clips = _photos()
    before = _holds(clips)
    after = _holds(clips, SongCues(quiet=QUIET))

    assert after[6:9] == [length + 2 * BEAT for length in before[6:9]]
    assert [i for i in range(len(clips)) if after[i] < before[i]] == [2, 10, 14, 19, 24, 28]
    assert sum(after) == sum(before)


def test_photos_in_a_chorus_give_back_a_beat_each():
    clips = _photos()
    before = _holds(clips)
    after = _holds(clips, SongCues(chorus=CHORUS))

    assert after[13:19] == [length - BEAT for length in before[13:19]]
    assert sum(after) == sum(before)


def test_the_song_leaves_videos_alone_and_a_second_of_every_photo_outside_its_fades():
    clips = _photos()
    for i in (9, 23):
        clips[i] = replace(clips[i], is_photo=False)
    before = _holds(clips, join="long_fade")
    after = _holds(clips, SongCues(quiet=QUIET, chorus=CHORUS), join="long_fade")

    assert [after[i] for i in (9, 23)] == [93, 93]
    assert min(after[1:-1]) - 2 * 30 >= FPS
    assert after[10] >= before[10] + BEAT


def test_when_the_whole_film_is_quiet_no_photo_can_pay_for_another():
    clips = _photos()
    assert _holds(clips, SongCues(quiet=((0.0, 100.0),))) == _holds(clips)


def test_the_film_still_lands_on_the_beat_and_keeps_its_length():
    clips = _photos()
    after = _holds(clips, SongCues(quiet=QUIET, chorus=CHORUS))
    joins = join_frames(after, ["cut"] * (len(clips) - 1), 15)

    assert sum(min(abs(join - b * FPS) for b in BEATS) <= 1 for join in joins) >= 0.9 * len(joins)
    assert abs(sum(after) - len(clips) * 93) <= BEAT


def test_only_redrawable_photos_and_slots_of_photos_can_take_two_beats():
    photo = _photos()[0]
    video = replace(photo, is_photo=False, tail_reach=0.15)
    clips = [
        video,
        replace(photo, is_title_screen=True),
        replace(photo, shows_map=True),
        replace(photo, moments=UnitMoments()),
        replace(photo, cells=(photo, video)),
        replace(photo, asset_id="fixed"),
        replace(photo, cells=(photo, photo)),
        *_photos()[:5],
    ]
    cues = SongCues(quiet=((0.0, 21.0),))
    cuts = ["cut"] * (len(clips) - 1)
    assert on_the_beat(clips, cuts, FPS, 15, (), 0.5, cues=cues) == clips

    def held(song):
        moved = on_the_beat(
            clips, cuts, FPS, 15, BEATS, 0.5, redrawn=lambda c: c.asset_id != "fixed", cues=song
        )
        return [int(clip.duration * FPS) for clip in moved]

    before, after = held(SongCues()), held(cues)
    assert after[:6] == before[:6]
    assert after[6] == before[6] + 2 * BEAT


def test_the_song_does_not_double_a_change_the_films_pace_already_made():
    clips = _photos()
    clips[6] = replace(clips[6], duration=3.6)
    clips[14] = replace(clips[14], duration=2.6)
    before = _holds(clips)
    after = _holds(clips, SongCues(quiet=QUIET, chorus=CHORUS))

    assert after[6:8] == [before[6], before[7] + 2 * BEAT]
    assert after[13:15] == [before[13] - BEAT, before[14]]


def test_when_only_one_quiet_photo_fits_the_first_one_gets_the_time():
    clips = _photos()[:5]
    before = _holds(clips)
    after = _holds(clips, SongCues(quiet=((0.0, 9.0),)))

    assert after[:3] == [before[0] + 2 * BEAT, *before[1:3]]
    assert sum(after) == sum(before)
