"""A video's part is chosen again when the trim shortens it (#3430)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from immich_memories.analysis.clips.clip_facts import WindowFacts
from immich_memories.analysis.clips.inside_part import choose_inside
from immich_memories.analysis.clips.speech import resolve_speech_cuts
from immich_memories.analysis.clips.video_windows import LastCut
from immich_memories.analysis.clips.window_placing import place_windows
from immich_memories.analysis.structure.record import shave_content_duration
from immich_memories.analysis.structure.video_parts import VideoParts

_RAW = 10.0
_SPLASH = 8.0


def _sound(loudest: float, *, seconds: float = _RAW) -> tuple[tuple[float, float], ...]:
    """A quiet recording with one loud moment, a reading every half second."""
    return tuple((i / 2, -15.0 if i / 2 == loudest else -40.0) for i in range(int(seconds * 2)))


def _facts(*, loudest: float = _SPLASH, speech=((7.0, 9.9),)) -> WindowFacts:
    still = tuple((i / 2, 100.0) for i in range(int(_RAW * 2)))
    return WindowFacts(still, tuple(speech), (0.0, _RAW), _sound(loudest))


def _resolvers(facts: dict[str, WindowFacts]):
    def windows(carriers):
        return place_windows(carriers, lambda asset, _hold: facts[asset], buffer=0.1)

    def speech(carriers):
        return resolve_speech_cuts(carriers, lambda asset: list(facts[asset].speech), buffer=0.1)

    return windows, speech


def _video(asset: str = "dog", seconds: float = 9.5) -> dict:
    return {"asset_id": asset, "kind": "video", "raw_seconds": _RAW, "seconds": seconds}


def _photo(asset: str, seconds: float = 4.0) -> dict:
    return {"asset_id": asset, "kind": "image", "seconds": seconds}


def _cut(facts: dict[str, WindowFacts], *photos: dict) -> tuple[list[dict], VideoParts]:
    windows, speech = _resolvers(facts)
    videos = [_video(asset) for asset in facts]
    asked = {video["asset_id"]: video["seconds"] for video in videos}
    return [*speech(windows(videos)), *photos], VideoParts(frozenset(facts), windows, speech, asked)


def _plays(carrier: dict, second: float) -> bool:
    return carrier["start_time"] <= second < carrier["end_time"]


def test_a_shortened_video_still_shows_its_loudest_moment():
    cut, parts = _cut({"dog": _facts()})
    [video] = cut
    assert video["end_time"] == _RAW and video["start_time"] == 0.0, "the whole video had room"

    shave_content_duration(cut, 9.0, parts=parts)

    assert _plays(video, _SPLASH)
    assert video["seconds"] <= 9.0
    assert video["end_time"] - video["start_time"] == pytest.approx(video["seconds"])


def test_a_shortened_video_keeps_to_the_part_it_had():
    # The busy stretch is only just busier than the opening: chosen afresh over the whole
    # recording, half a second less tips the part from the one to the other.
    busy = tuple((i / 2, 80.0 if i < 9 else 100.0 if 24 <= i < 34 else 1.0) for i in range(40))
    facts = {"ride": WindowFacts(busy, (), (0.0, 20.0), ())}
    windows, speech = _resolvers(facts)
    parts = VideoParts(frozenset(facts), windows, speech, {"ride": 5.0})
    unplaced = _video("ride", 5.0) | {"raw_seconds": 20.0}
    [ride] = windows([unplaced])
    assert ride["start_time"] == 11.75
    assert windows([unplaced | {"seconds": 4.5}])[0]["start_time"] == 0.0

    shave_content_duration([ride], 4.0, parts=parts)

    assert ride["seconds"] == pytest.approx(4.0)
    assert ride["start_time"] >= 11.75 and ride["end_time"] <= 16.75


def test_half_a_second_never_costs_a_sentence():
    # Two lines fill the video but for its first half second: once that is gone, it can only
    # give a whole line.
    talk = _facts(loudest=1.0, speech=((0.5, 4.0), (6.0, 9.9)))
    cut, parts = _cut({"dog": talk}, _photo("a", 4.5), _photo("b", 4.5))

    shave_content_duration(cut, 17.6, parts=parts)

    [video, *photos] = cut
    for left, right in video["speech_regions"]:
        assert video["start_time"] <= left and right <= video["end_time"], "a photo could give"
    assert [c["seconds"] for c in photos] == [4.0, 4.0]


def test_a_sentence_goes_only_when_nothing_else_can_give():
    talk = _facts(loudest=1.0, speech=((0.5, 4.0), (6.0, 9.9)))
    cut, parts = _cut({"dog": talk}, _photo("a", 3.5))

    shave_content_duration(cut, 13.0, parts=parts)

    video = cut[0]
    assert sum(c["seconds"] for c in cut) <= 13.0
    for left, right in video["speech_regions"]:
        assert not left < video["start_time"] < right
        assert not left < video["end_time"] < right


def test_what_a_sentence_gives_too_much_goes_back_to_the_photos():
    talk = _facts(loudest=1.0, speech=((0.5, 4.0), (6.0, 9.9)))
    cut, parts = _cut({"dog": talk}, _photo("a"), _photo("b"))

    # The photos can give a second between them, and the film is a little longer than that.
    shave_content_duration(cut, 16.3, parts=parts)

    assert cut[0]["seconds"] < 7.0, "one of its lines had to go"
    assert [c["seconds"] for c in cut[1:]] == [4.0, 4.0]


def test_no_photo_pays_for_the_sentences_a_video_finished():
    # Five seconds were asked. Its two lines made it nine, and either of them is a shot.
    talk = _facts(loudest=6.5, speech=((0.1, 4.4), (4.8, 8.9)))
    windows, speech = _resolvers({"dog": talk})
    [placed] = speech(windows([_video(seconds=5.0)]))
    assert placed["seconds"] > 8.0
    cut = [placed, _photo("a"), _photo("b")]
    parts = VideoParts(frozenset({"dog"}), windows, speech, {"dog": 5.0})

    shave_content_duration(cut, 16.0, parts=parts)

    assert [c["seconds"] for c in cut[1:]] == [4.0, 4.0]
    assert _plays(cut[0], 6.5)
    assert 3.5 <= cut[0]["seconds"] <= 5.5
    for left, right in cut[0]["speech_regions"]:
        assert not left < cut[0]["start_time"] < right
        assert not left < cut[0]["end_time"] < right


def test_an_exchange_that_still_fits_is_kept_in_one_piece():
    # A question and its answer, then a longer line: five seconds hold the pair, or the line.
    facts = _facts(loudest=20.0, speech=((0.1, 1.9), (2.3, 4.4), (5.9, 9.9)))
    exchanges = [[0.0, 4.5], [5.8, 10.0]]
    part = LastCut(0.0, _RAW, exchanges)

    cut = choose_inside(facts, part, hold=5.0, shortest=3.5, sentences=facts.speech)

    assert (cut.start, cut.start + cut.seconds) in [(0.0, 5.0), (5.0, 10.0)]
    assert cut.speech == exchanges


def test_a_single_sentence_may_take_longer_than_asked_and_nothing_else_does():
    facts = _facts(loudest=20.0, speech=((0.0, 5.2), (5.3, 10.0)))
    part = LastCut(0.0, _RAW, [[0.0, 10.0]])

    cut = choose_inside(facts, part, hold=4.0, shortest=3.5, sentences=facts.speech)

    assert (cut.start, cut.seconds) == (5.3, 4.7)


def test_a_sentence_past_the_longest_hold_is_left_out_whole():
    # Ten seconds end inside the last line, which would take the shot past twelve.
    [shot] = resolve_speech_cuts(
        [_video(seconds=10.0) | {"raw_seconds": 20.0, "start_time": 0.0}],
        lambda _asset: [(0.0, 4.0), (5.5, 8.0), (9.5, 14.5)],
        buffer=0.0,
    )

    assert (shot["start_time"], shot["end_time"]) == (0.0, 9.5)


def test_a_later_trim_hands_back_what_an_earlier_one_took():
    talk = _facts(loudest=1.0, speech=((0.5, 4.0), (6.0, 9.9)))
    cut, parts = _cut({"dog": talk}, _photo("a"), _photo("b"))
    given: list = []
    shave_content_duration(cut, 16.6, parts=parts, given=given)
    assert [c["seconds"] for c in cut[1:]] == [3.5, 3.5]

    # The film turns out a moment longer once its files are read.
    shave_content_duration(cut, 16.3, parts=parts, given=given)

    assert cut[0]["seconds"] < 7.0, "one of its lines had to go"
    assert [c["seconds"] for c in cut[1:]] == [4.0, 4.0]


def test_a_part_the_owner_chose_keeps_its_start():
    chosen = _video() | {"start_time": 0.0, "end_time": 9.5, "seconds": 9.5}
    parts = VideoParts(frozenset(), *_resolvers({"dog": _facts(speech=())}))

    shave_content_duration([chosen], 8.0, parts=parts)

    assert (chosen["start_time"], chosen["end_time"]) == (0.0, 8.0)


def test_a_new_part_never_leaves_the_film_too_long():
    """The splash comes with a long line: shown there, the video could not get any shorter."""
    line = _facts(speech=((4.0, 9.9),))
    cut, parts = _cut({"dog": line}, _photo("a", 4.0))

    shave_content_duration(cut, 7.5, parts=parts)

    assert sum(c["seconds"] for c in cut) <= 7.5


def test_the_planned_film_keeps_the_moment_of_a_video_it_shortens(tmp_path):
    from immich_memories.analysis.structure.planner import plan_structure
    from immich_memories.api.models import AssetType
    from immich_memories.processing.editorial_timing import build_editorial_timing_policy
    from tests.test_editorial_duration_planner_integration import source
    from tests.test_editorial_timing import _ports

    captured = source(tmp_path, seconds=60, pictures=7)
    captured = replace(
        captured,
        assets={
            key: asset.model_copy(update={"type": AssetType.VIDEO, "duration_seconds": _RAW})
            for key, asset in captured.assets.items()
        },
    )
    timing = build_editorial_timing_policy(
        config=captured.config,
        target_seconds=60,
        memory_type=captured.case.product,
        transition="cut",
    )
    windows, speech = _resolvers(dict.fromkeys(captured.assets, _facts()))

    plan = plan_structure(
        replace(captured, render_timing=timing),
        # WHY: the two resolvers stand for the clip's playback and the speech detector.
        replace(_ports(), resolve_windows=windows, resolve_speech=speech),
    ).plan

    videos = [c for c in plan["carriers"] if c["kind"] == "video"]
    assert any(c["seconds"] < _RAW for c in videos), "the film had to shorten some"
    assert [c["asset_id"] for c in videos if not _plays(c, _SPLASH)] == []
