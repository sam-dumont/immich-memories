"""J and L cuts: which joins split their sound, how far, and that the film keeps its length (#2474)."""

from __future__ import annotations

import pytest

from immich_memories.processing.split_edits import (
    SAMPLE_RATE,
    SPLIT_BLEND,
    SPLIT_LONGEST,
    SPLIT_SHORTEST,
    SPLIT_USUAL,
    ClipSound,
    describe_splits,
    sound_joins,
    sound_reach,
    split_offsets,
)

FADE = 0.5


def _video(length: float = 4.0, *speech: tuple[float, float], margin: float = 0.8) -> ClipSound:
    return ClipSound(length, margin, margin, tuple(speech), splits=True)


def test_an_incoming_video_that_opens_on_speech_leads_with_its_sound() -> None:
    quiet, talking = _video(4.0), _video(4.0, (0.1, 2.0))
    assert split_offsets([quiet, talking], ["cut"], FADE) == [-SPLIT_USUAL]


def test_a_sentence_begun_before_the_picture_is_heard_from_its_first_word() -> None:
    quiet, talking = _video(4.0), _video(4.0, (-0.35, 2.0))
    [offset] = split_offsets([quiet, talking], ["cut"], FADE)
    # The sound starts 0.1 s before the word does, and the blend is over by then.
    assert -offset - SPLIT_BLEND / 2 >= 0.35


def test_an_outgoing_video_that_ends_on_speech_trails_its_sound() -> None:
    talking, quiet = _video(4.0, (2.0, 3.8)), _video(4.0)
    assert split_offsets([talking, quiet], ["cut"], FADE) == [SPLIT_USUAL]


def test_a_word_running_past_the_last_frame_is_heard_to_its_end() -> None:
    talking, quiet = _video(4.0, (3.0, 4.25)), _video(4.0)
    [offset] = split_offsets([talking, quiet], ["cut"], FADE)
    # The outgoing sound is whole until the blend into the next one starts.
    assert offset - SPLIT_BLEND / 2 >= 0.25


def test_two_videos_talking_across_the_join_keep_their_sound_with_their_picture() -> None:
    before, after = _video(4.0, (2.0, 3.9)), _video(4.0, (0.05, 2.0))
    assert split_offsets([before, after], ["cut"], FADE) == [0.0]


@pytest.mark.parametrize(
    "other",
    [
        ClipSound(4.0),  # a still or a card: no sound of its own to move
        ClipSound(4.0, 0.8, 0.8, (), splits=False),  # a video whose sound is music
    ],
)
def test_a_split_needs_two_videos(other: ClipSound) -> None:
    talking = _video(4.0, (0.1, 2.0))
    assert split_offsets([other, talking], ["cut"], FADE) == [0.0]
    assert split_offsets([_video(4.0, (2.0, 3.9)), other], ["cut"], FADE) == [0.0]


def test_a_dip_takes_the_sound_down_with_the_picture() -> None:
    assert split_offsets([_video(4.0), _video(4.0, (0.1, 2.0))], ["dip"], FADE) == [0.0]


def test_a_split_never_cuts_a_word_of_the_clip_that_gives_way() -> None:
    # The outgoing video's last word ends 0.4 s before its picture: a J may only take
    # the sound after it, which is too short to be worth a split.
    assert split_offsets([_video(4.0, (2.0, 3.6)), _video(4.0, (0.1, 2.0))], ["cut"], FADE) == [0.0]
    # The incoming video speaks 0.35 s in: an L may only run on until just before it.
    [offset] = split_offsets([_video(4.0, (2.0, 4.2)), _video(4.0, (0.7, 2.0))], ["cut"], FADE)
    assert 0 < offset + SPLIT_BLEND / 2 <= 0.7 - 0.05


def test_a_split_stops_short_of_another_word_beyond_the_window() -> None:
    # A word 0.2 s before the incoming picture belongs to another sentence: the lead
    # would start inside it, so the join keeps its sound with its picture.
    after = _video(4.0, (-0.6, -0.2), (0.1, 2.0))
    assert split_offsets([_video(4.0), after], ["cut"], FADE) == [0.0]


def test_a_split_never_reaches_past_the_sound_kept_beyond_the_window() -> None:
    after = ClipSound(4.0, 0.2, 0.8, ((0.1, 2.0),), splits=True)
    assert split_offsets([_video(4.0), after], ["cut"], FADE) == [0.0]


def test_a_short_clip_keeps_most_of_its_own_sound() -> None:
    short = _video(1.2, (0.1, 1.0))
    assert split_offsets([_video(4.0, (2.0, 3.8)), short], ["cut"], FADE) == [0.0]


def test_offsets_stay_inside_the_split_range() -> None:
    talking = _video(4.0, (-3.0, 2.0))
    [offset] = split_offsets([_video(4.0), talking], ["fade"], FADE)
    assert -offset == pytest.approx(SPLIT_LONGEST)
    assert SPLIT_SHORTEST <= SPLIT_USUAL <= SPLIT_LONGEST


@pytest.mark.parametrize("kind", ["cut", "fade", "long_fade"])
@pytest.mark.parametrize("offset", [-0.5, 0.0, 0.4])
def test_the_sound_keeps_the_pictures_length_to_the_sample(kind: str, offset: float) -> None:
    lengths = [4.0, 3.0]
    [join] = sound_joins([kind], [offset], FADE)
    reach = sound_reach([kind], [offset], FADE, 2)
    sound = sum(round(length * SAMPLE_RATE) + head + tail
                for length, (head, tail) in zip(lengths, reach, strict=True)) - join.overlap  # fmt: skip
    picture_overlap = {"cut": 0, "fade": FADE, "long_fade": 2 * FADE}[kind]
    assert sound == round((sum(lengths) - picture_overlap) * SAMPLE_RATE)


def test_a_split_on_a_cut_blends_and_a_matched_cut_butts() -> None:
    split, matched, fade = sound_joins(["cut", "cut", "fade"], [-0.5, 0.0, 0.3], FADE)
    assert (split.overlap, split.curve) == (round(SPLIT_BLEND * SAMPLE_RATE), "qsin")
    assert matched.overlap == 0
    assert (fade.overlap, fade.curve) == (FADE * SAMPLE_RATE, "tri")


def test_a_j_moves_the_incoming_sound_earlier_and_an_l_the_outgoing_later() -> None:
    # J at the first join, L at the second: the middle clip leads and trails.
    reach = sound_reach(["cut", "fade"], [-0.5, 0.4], FADE, 3)
    blend = round(SPLIT_BLEND / 2 * SAMPLE_RATE)
    assert reach[0] == (0, -24_000 + blend)
    assert reach[1] == (24_000 + blend, 19_200)
    assert reach[2] == (-19_200, 0)


def test_describe_splits() -> None:
    assert describe_splits([-0.5, 0.0, 0.3, 0.0]) == "1 J, 1 L, 2 with their picture"


def test_describe_splits_says_where_each_one_is_in_the_film() -> None:
    # Four 4 s clips: a cut, a fade (its picture overlaps 0.5 s, the join in its middle), a cut.
    lengths = [4.0, 4.0, 4.0, 4.0]
    offsets = [-0.5, 0.0, 0.3]
    assert describe_splits(offsets, lengths, ["cut", "fade", "cut"], FADE) == (
        "1 J, 1 L, 1 with their picture: J 0.50 s at 0:04.0, L 0.30 s at 0:11.5"
    )
