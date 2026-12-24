"""The beat pass moves each join onto the music's beat, within what each shot allows (#2473)."""

from __future__ import annotations

import random
from dataclasses import replace
from pathlib import Path

import pytest

from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.beat_cuts import Shot, beat_frames, join_frames, on_the_beat
from immich_memories.processing.join_policy import edge_frames
from immich_memories.processing.song_cues import SongCues

FPS = 30
FADE = 15  # frames
PERIOD = 0.5  # 120 BPM


def _beats(offset: float = 0.0, seconds: float = 120.0) -> list[float]:
    return [offset + i * PERIOD for i in range(int(seconds / PERIOD))]


def test_join_frames_put_a_fade_in_the_middle_of_its_overlap() -> None:
    assert join_frames([90, 90, 90], ["cut", "fade"], FADE) == [90.0, 172.5]


def test_photos_move_their_joins_onto_the_nearest_beat() -> None:
    # Joins at 3.1 s and 6.1 s; beats every half second.
    shots = [Shot(93, grow=15, shrink=15), Shot(90, grow=15, shrink=15), Shot(90)]
    frames = beat_frames(shots, ["cut", "cut"], FADE, FPS, _beats(), PERIOD)
    assert join_frames(frames, ["cut", "cut"], FADE) == [90.0, 180.0]


def test_a_video_only_grows_and_by_at_most_150_ms() -> None:
    # Join at 3.05 s: the beat before is out of reach (a video never loses selected
    # frames), the one after (3.5 s) is 450 ms away. It stays where it was.
    shots = [Shot(91, grow=4), Shot(90)]
    assert beat_frames(shots, ["cut"], FADE, FPS, _beats(), PERIOD) == [91, 90]
    # Join at 3.4 s: the beat at 3.5 s is three frames on.
    shots = [Shot(102, grow=4), Shot(90)]
    assert beat_frames(shots, ["cut"], FADE, FPS, _beats(), PERIOD) == [105, 90]


def test_a_shot_that_cannot_move_keeps_its_length() -> None:
    shots = [Shot(97), Shot(90)]  # a title card or a Live Photo's certified interval
    assert beat_frames(shots, ["cut"], FADE, FPS, _beats(), PERIOD) == [97, 90]


def test_a_fade_is_centred_on_the_beat() -> None:
    shots = [Shot(100, grow=15, shrink=15), Shot(90)]
    frames = beat_frames(shots, ["fade"], FADE, FPS, _beats(), PERIOD)
    middle = join_frames(frames, ["fade"], FADE)[0]
    assert middle / FPS == pytest.approx(3.0, abs=0.5 / FPS)


def test_the_film_drifts_by_at_most_one_beat() -> None:
    # Every photo is a third of a beat long: each join wants to move the same way.
    shots = [Shot(95, grow=15, shrink=15) for _ in range(40)]
    frames = beat_frames(shots, ["cut"] * 39, FADE, FPS, _beats(), PERIOD)
    assert abs(sum(frames) - 95 * 40) <= PERIOD * FPS


def test_with_no_beat_the_film_is_unchanged() -> None:
    shots = [Shot(93, grow=15, shrink=15), Shot(91, grow=4), Shot(90)]
    assert beat_frames(shots, ["cut", "fade"], FADE, FPS, [], PERIOD) == [93, 91, 90]


def test_a_metronome_film_lands_most_joins_on_the_beat() -> None:
    # A mixed film: photos of 2.4 to 4.4 s, videos with a little footage past their window.
    lengths = [72, 101, 88, 131, 95, 77, 120, 84, 99, 110, 93, 86, 125, 79, 104, 90]
    shots = [
        Shot(n, grow=15, shrink=15) if i % 3 else Shot(n, grow=4) for i, n in enumerate(lengths)
    ]
    kinds = ["cut", "fade"] * 7 + ["cut"]
    frames = beat_frames(shots, kinds, FADE, FPS, _beats(offset=0.12), PERIOD)
    beats = [b * FPS for b in _beats(offset=0.12)]
    on_beat = [min(abs(join - b) for b in beats) <= 1 for join in join_frames(frames, kinds, FADE)]
    # A photo can reach any beat; a video's lands when a beat is within its 150 ms.
    assert sum(on_beat) >= 0.8 * len(on_beat)


def test_a_join_is_not_moved_when_it_would_push_later_joins_off_the_beat() -> None:
    # A photo 3 frames short of a beat, then two long videos whose cuts are on the beat
    # already: moving the photo's cut would push both videos' cuts 3 frames late, and a
    # video can't give the frames back. One-at-a-time choice lands 1 join; the pass lands 2.
    shots = [Shot(87, grow=15, shrink=15), Shot(363, grow=4), Shot(360, grow=4), Shot(90)]
    frames = beat_frames(shots, ["cut"] * 3, FADE, FPS, _beats(), PERIOD)
    assert frames[:3] == [87, 363, 360]


def _clicks(bpm: float, offset: float, seconds: float = 20.0, rate: int = 48_000):
    import numpy as np

    rng = np.random.default_rng(7)
    mono = 0.02 * rng.standard_normal(int(seconds * rate)).astype(np.float32)
    for beat in np.arange(offset, seconds, 60.0 / bpm):
        start = int(beat * rate)
        mono[start : start + 480] += np.hanning(480).astype(np.float32) * np.sign(
            rng.standard_normal(480)
        ).astype(np.float32)
    return mono


def test_a_click_track_reads_back_its_beats_within_a_frame() -> None:
    from immich_memories.audio.beat_grid import beats_in

    beats, period = beats_in(_clicks(120, 0.37))
    assert period == pytest.approx(0.5, abs=0.005)
    expected = [0.37 + i * 0.5 for i in range(len(beats))]
    assert len(beats) >= 38
    assert max(abs(a - b) for a, b in zip(beats, expected, strict=False)) <= 1 / FPS


def test_noise_or_a_held_note_has_no_beat() -> None:
    import numpy as np

    from immich_memories.audio.beat_grid import beats_in

    rng = np.random.default_rng(3)
    noise = 0.3 * rng.standard_normal(20 * 48_000).astype(np.float32)
    assert beats_in(noise) == ((), 0.0)
    t = np.arange(20 * 48_000) / 48_000
    held = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    assert beats_in(held) == ((), 0.0)


def _clip(seconds: float, **kind):
    from pathlib import Path

    from immich_memories.processing.assembly_config import AssemblyClip

    return AssemblyClip(Path("clip.mp4"), seconds, **kind)


def test_on_the_beat_moves_photos_and_videos_and_leaves_cards() -> None:
    from immich_memories.processing.beat_cuts import on_the_beat

    clips = [
        _clip(3.0, is_title_screen=True),  # a card never moves
        _clip(3.1, is_photo=True),  # its join at 6.1 s moves to 6.0 s
        _clip(3.0, tail_reach=0.15),  # join at 9.0 s: on a beat already
        _clip(3.4, tail_reach=0.15),  # join at 12.4 s: grows to 12.5 s
        _clip(3.0, is_photo=True),
    ]
    moved = on_the_beat(clips, ["cut"] * 4, FPS, FADE, _beats(), PERIOD)
    assert [int(c.duration * FPS) for c in moved] == [90, 90, 90, 105, 90]
    assert moved[0] is clips[0]


def test_a_photo_the_run_cannot_draw_again_keeps_its_length() -> None:
    from immich_memories.processing.beat_cuts import on_the_beat

    # Its move is planned over its length: held longer it would freeze on its last frame.
    clips = [_clip(3.1, is_photo=True), _clip(3.0, is_photo=True)]
    moved = on_the_beat(clips, ["cut"], FPS, FADE, _beats(), PERIOD, redrawn=lambda _clip: False)
    assert moved == clips


def test_on_the_beat_keeps_a_photo_long_enough_for_its_fades() -> None:
    from immich_memories.processing.beat_cuts import on_the_beat

    # A 2.2 s photo between two long fades (1 s each side) has less than a second of
    # its own: it may grow onto a beat, never shrink.
    clips = [_clip(3.0, is_photo=True), _clip(2.2, is_photo=True), _clip(3.0, is_photo=True)]
    moved = on_the_beat(clips, ["long_fade", "long_fade"], FPS, FADE, _beats(0.2), PERIOD)
    assert int(moved[1].duration * FPS) >= 66


def test_on_the_beat_without_beats_hands_back_the_same_clips() -> None:
    from immich_memories.processing.beat_cuts import on_the_beat

    clips = [_clip(3.1, is_photo=True), _clip(3.0)]
    assert on_the_beat(clips, ["cut"], FPS, FADE, (), 0.0) == clips


def test_a_worker_film_a_beat_long_passes_only_when_its_cuts_were_on_the_beat() -> None:
    from immich_memories.generate import GenerationError
    from immich_memories.processing.remote_render import check_film_length

    clips = [object()] * 6  # a frame of slack per clip: 0.25 s
    with pytest.raises(GenerationError):
        check_film_length(20.9, 20.0, clips)
    assert check_film_length(20.4, 20.0, clips, beat=0.5) is None


def test_a_local_film_a_beat_over_budget_is_not_a_warning(tmp_path) -> None:
    from immich_memories.config.loader import Config
    from immich_memories.generate import GenerationParams
    from immich_memories.generate_timeline import validate_final_duration

    params = GenerationParams(
        clips=[], output_path=tmp_path / "film.mp4", config=Config(), target_duration_seconds=60.0
    )
    over = validate_final_duration(params, 61.6)
    params.beat_period = 0.6
    assert over is not None
    assert validate_final_duration(params, 61.6) is None


def _groove(seconds: float = 20.0, rate: int = 48_000):
    """A drum loop at 112 BPM from 0.16 s: kick on each beat, snare on two and four, and a
    hi-hat on every off-beat, quieter but the brightest sound in the loop."""
    import numpy as np

    rng = np.random.default_rng(11)
    mono = np.zeros(int(seconds * rate), dtype=np.float32)
    period = 60.0 / 112
    tail = np.arange(int(0.15 * rate)) / rate
    kick = (np.sin(2 * np.pi * 55 * tail) * np.exp(-tail * 25)).astype(np.float32)
    snare = (rng.standard_normal(tail.size) * np.exp(-tail * 30)).astype(np.float32)
    hat = (np.diff(rng.standard_normal(481)) * np.exp(-np.arange(480) / 60.0)).astype(np.float32)
    kicks = np.arange(0.16, seconds - 0.3, period)
    for count, beat in enumerate(kicks):
        start = int(beat * rate)
        mono[start : start + kick.size] += 0.8 * kick
        if count % 2:
            mono[start : start + snare.size] += 0.3 * snare
        off = int((beat + period / 2) * rate)
        mono[off : off + hat.size] += 0.3 * hat
    return mono, kicks


def test_the_beat_is_the_kick_not_the_brighter_hi_hat_between_kicks() -> None:
    import numpy as np

    from immich_memories.audio.beat_grid import beats_in

    mono, kicks = _groove()
    beats, _period = beats_in(mono)
    assert len(beats) >= 30
    assert max(min(abs(kicks - beat)) for beat in beats) <= 1 / FPS
    assert isinstance(beats[0], float) and np.all(np.diff(beats) > 0)


class _Prober:
    def detect_max_framerate(self, _clips) -> int:
        return FPS


def test_a_certified_clip_keeps_the_length_the_beat_gave_it_through_composition() -> None:
    """The beat sets lengths before titles; the composition check holds clips to them."""
    from pathlib import Path

    from immich_memories.processing.assembly_config import (
        AssemblyClip,
        AssemblySettings,
        TransitionType,
        standalone_assembly_encoding_plan,
    )
    from immich_memories.processing.title_inserter import TitleInserter

    settings = AssemblySettings(
        encoding_plan=standalone_assembly_encoding_plan(28),
        transition=TransitionType.CUT,
        beat_times=tuple(0.5 * i for i in range(20)),
        beat_period=0.5,
        certified_content_intervals={"video": (0.0, 2.9)},
    )
    clips = [
        AssemblyClip(Path("video.mp4"), 2.9, asset_id="video", tail_reach=0.15),
        AssemblyClip(Path("after.mp4"), 2.0, asset_id="after"),
    ]
    played: list[AssemblyClip] = []

    def assemble(final, output, _progress=None):
        played.extend(final)
        return output

    TitleInserter(settings, _Prober()).assemble_with_titles(clips, Path("film.mp4"), assemble)

    assert int(played[0].duration * FPS) == 90


def _slot(*cells, seconds: float = 3.1, **kind):
    photos = all(cell.is_photo for cell in cells)
    return _clip(seconds, asset_id="slot", is_photo=photos, cells=cells, **kind)


@pytest.mark.parametrize(
    ("seconds", "lands"),
    # Its photos' own 4 s and its motion take 6.2 s: from 6.3 s, 6 s is out of reach.
    [(6.6, 6.5), (6.9, 7.0), (6.3, 6.5)],
)
def test_a_shared_slot_of_photos_leaves_on_the_nearest_beat_it_can(seconds, lands) -> None:
    from immich_memories.processing.beat_cuts import on_the_beat
    from immich_memories.processing.slot_timing import SlotTiming

    photo = _clip(4.0, is_photo=True)
    slot = _slot(photo, photo, seconds=seconds, slot_timing=SlotTiming(seconds, 0.5, 0.5, "slide"))
    clips = [_clip(3.0, is_title_screen=True), slot, _clip(3.0, is_photo=True)]

    moved = on_the_beat(clips, ["cut", "cut"], FPS, FADE, _beats(), PERIOD)

    assert int(moved[1].duration * FPS) == lands * FPS


def test_a_shared_slot_never_stands_for_less_than_its_longest_photo_does_alone() -> None:
    from immich_memories.processing.beat_cuts import on_the_beat
    from immich_memories.processing.slot_timing import SlotTiming

    photo = _clip(4.0, is_photo=True)
    for offset in (0.0, 0.1, 0.2, 0.3, 0.4):
        timing = SlotTiming(6.2, 0.5, 0.5, "slide")
        clips = [_slot(photo, photo, seconds=6.2, slot_timing=timing), _clip(3.0, is_photo=True)]
        (slot, _) = on_the_beat(clips, ["cut"], FPS, FADE, _beats(offset), PERIOD)
        assert int(slot.duration * FPS) / FPS - sum(timing.regions) >= 4.0 - 1e-6


@pytest.mark.parametrize(("reaches", "frames"), [((0.15, 0.15), 105), ((0.15, 0.0), 102)])
def test_a_shared_slot_with_a_video_moves_as_far_as_its_videos_can(reaches, frames) -> None:
    from immich_memories.processing.beat_cuts import on_the_beat

    # Its join at 3.4 s; the beat at 3.5 s is three frames on.
    slot = _slot(*(_clip(3.0, tail_reach=r) for r in reaches), seconds=102.5 / FPS)
    moved = on_the_beat([slot, _clip(3.0)], ["cut"], FPS, FADE, _beats(), PERIOD)

    assert int(moved[0].duration * FPS) == frames


def test_a_shared_slot_the_run_cannot_draw_again_keeps_its_length() -> None:
    from immich_memories.processing.beat_cuts import on_the_beat

    slot = _slot(_clip(2.0, is_photo=True), _clip(2.0, is_photo=True))
    clips = [_clip(3.1, is_photo=True), slot, _clip(3.1, is_photo=True)]

    moved = on_the_beat(
        clips, ["cut", "cut"], FPS, FADE, _beats(), PERIOD, redrawn=lambda clip: not clip.cells
    )

    assert moved[1] is slot
    assert moved[0].duration != clips[0].duration


@pytest.mark.parametrize("seed", range(40))
def test_a_film_without_a_shared_slot_keeps_every_frame_whatever_slots_can_do(seed) -> None:
    """The lengths are the ones photos' and videos' own rules give, written out here."""
    import random

    from immich_memories.processing.beat_cuts import on_the_beat

    rng = random.Random(seed)
    kinds = [rng.choice(["cut", "fade", "long_fade"]) for _ in range(11)]
    clips = [
        _clip(rng.uniform(1.5, 6.0), is_photo=True)
        if rng.random() < 0.6
        else _clip(rng.uniform(1.5, 6.0), tail_reach=rng.uniform(0, 0.3))
        for _ in range(12)
    ]
    edges = {"cut": 0, "fade": FADE, "long_fade": 2 * FADE}
    shots = []
    for clip, before, after in zip(clips, ["cut", *kinds], [*kinds, "cut"], strict=True):
        length = int(clip.duration * FPS)
        own = length - edges[before] - edges[after] - FPS
        shots.append(
            Shot(length, grow=15, shrink=max(0, min(15, own)))
            if clip.is_photo
            else Shot(length, grow=int(min(clip.tail_reach, 0.15) * FPS + 1e-6))
        )

    moved = on_the_beat(clips, kinds, FPS, FADE, _beats(0.13), PERIOD)

    expected = beat_frames(shots, kinds, FADE, FPS, _beats(0.13), PERIOD)
    assert [int(c.duration * FPS) for c in moved] == expected


def _bars(seconds: float = 400.0) -> list[float]:
    return _beats(seconds=seconds)[::4]


def _on(frames: list[int], kinds: list[str], times: list[float]) -> int:
    targets = [t * FPS for t in times]
    joins = join_frames(frames, kinds, FADE)
    return sum(min(abs(join - t) for t in targets) <= 1 for join in joins)


def _random_film(seed: int) -> tuple[list[Shot], list[str]]:
    """Photos, videos, and shots that can't move, joined by cuts and fades."""
    rng = random.Random(seed)
    kinds_of_shot = [(15, 15), (15, 15), (4, 0), (0, 0)]
    shots = [
        Shot(rng.randint(70, 180), *rng.choice(kinds_of_shot)) for _ in range(rng.randint(4, 30))
    ]
    return shots, [rng.choice(["cut", "fade"]) for _ in shots[1:]]


def test_a_bar_line_is_preferred_over_a_nearer_beat() -> None:
    # Join at 3.1 s: the beat at 3.0 s is nearest, the bar line at 3.5 s is within reach.
    shots = [Shot(93, grow=15, shrink=15), Shot(90)]
    bars = [1.5, 3.5, 5.5]
    assert beat_frames(shots, ["cut"], FADE, FPS, _beats(), PERIOD, bars) == [105, 90]


def test_bar_lines_never_cost_a_join_on_the_beat_and_keep_the_film_within_one_beat() -> None:
    gained = 0
    for seed in range(200):
        shots, kinds = _random_film(seed)
        plain = beat_frames(shots, kinds, FADE, FPS, _beats(0.12, 400), PERIOD)
        bars = [0.12 + bar for bar in _bars()]
        sung = beat_frames(shots, kinds, FADE, FPS, _beats(0.12, 400), PERIOD, bars)
        assert _on(sung, kinds, _beats(0.12, 400)) >= _on(plain, kinds, _beats(0.12, 400))
        assert abs(sum(sung) - sum(s.frames for s in shots)) <= PERIOD * FPS
        for shot, now in zip(shots, sung, strict=True):
            assert shot.frames - shot.shrink <= now <= shot.frames + shot.grow
        gained += _on(sung, kinds, bars) - _on(plain, kinds, bars)
    assert gained > 0


def _clip(seconds: float, **kind) -> AssemblyClip:
    return AssemblyClip(Path("shot.mp4"), seconds, **kind)


def _mixed_clips(seed: int) -> list[AssemblyClip]:
    rng = random.Random(seed)
    kinds = [
        {"is_photo": True},
        {"is_photo": True},
        {"tail_reach": 0.4},
        {"is_title_screen": True},
        {},  # a video with nothing past its window, or a Live Photo's certified interval
    ]
    return [_clip(rng.uniform(2.2, 6.0), **rng.choice(kinds)) for _ in range(rng.randint(4, 24))]


def _sung(clips: list[AssemblyClip], kinds: list[str], cues: SongCues) -> list[AssemblyClip]:
    return on_the_beat(clips, kinds, FPS, FADE, _beats(0.12, 400), PERIOD, cues=cues)


@pytest.mark.parametrize("seed", range(40))
def test_with_no_bar_lines_every_film_keeps_the_frames_it_had(seed: int) -> None:
    clips = _mixed_clips(seed)
    kinds = ["cut", "fade"] * len(clips)
    kinds = kinds[: len(clips) - 1]
    plain = on_the_beat(clips, kinds, FPS, FADE, _beats(0.12, 400), PERIOD)
    assert _sung(clips, kinds, SongCues()) == plain


@pytest.mark.parametrize("seed", range(40))
def test_bar_lines_keep_every_limit_of_every_shot(seed: int) -> None:
    clips = _mixed_clips(seed)
    kinds = (["cut", "fade"] * len(clips))[: len(clips) - 1]
    after = _sung(clips, kinds, SongCues(tuple(0.12 + bar for bar in _bars())))
    assert len(after) == len(clips)
    sides = ["cut", *kinds, "cut"]
    for index, (old, new) in enumerate(zip(clips, after, strict=True)):
        was, now = int(old.duration * FPS), int(new.duration * FPS)
        assert (old.is_photo, old.tail_reach, old.path) == (new.is_photo, new.tail_reach, new.path)
        if old.is_title_screen or not (old.is_photo or old.tail_reach):
            assert new.duration == old.duration
        elif old.is_photo:
            assert abs(now - was) <= PERIOD * FPS
            edges = sum(edge_frames(kind, FADE) for kind in sides[index : index + 2])
            assert now >= min(was, FPS + edges)  # a second of its own outside its fades
        else:
            assert was <= now <= was + int(0.15 * FPS)


# Forty photographs of 3.1 s: the join into shot 20 falls about 56 s in.
_MOMENT = 20


def _photos(count: int = 40, seconds: float = 3.1) -> list[AssemblyClip]:
    return [_clip(seconds, is_photo=True, asset_id=f"a{i}") for i in range(count)]


def _moment_join(clips: list[AssemblyClip], kinds: list[str], at: int = _MOMENT) -> float:
    return join_frames([int(c.duration * FPS) for c in clips], kinds, FADE)[at - 1] / FPS


def _to_peak(
    clips: list[AssemblyClip], shift: float, at: int = _MOMENT
) -> tuple[list[AssemblyClip], list[str], float]:
    """The film cut with its song's peak ``shift`` seconds from the moment."""
    kinds = ["fade"] * (len(clips) - 1)
    beats = _beats(0.12, 400)
    peak = min(beats, key=lambda beat: abs(beat - _moment_join(clips, kinds, at) - shift))
    cues = SongCues(peak=peak, moment=f"a{at}")
    return _sung(clips, kinds, cues), kinds, peak


def _length(clips: list[AssemblyClip]) -> int:
    return sum(int(c.duration * FPS) for c in clips)


@pytest.mark.parametrize("shift", [-3.0, 3.0], ids=["3s-early", "3s-late"])
def test_the_moment_lands_on_a_peak_within_reach(shift: float) -> None:
    clips = _photos()
    after, kinds, peak = _to_peak(clips, shift)
    assert _moment_join(after, kinds) == pytest.approx(peak, abs=1.5 / FPS)
    assert abs(_length(after) - _length(clips)) <= PERIOD * FPS
    for old, new in zip(clips, after, strict=True):
        assert abs(int(new.duration * FPS) - int(old.duration * FPS)) <= PERIOD * FPS


def test_the_change_is_spread_over_the_photos_before_and_after() -> None:
    clips = _photos()
    after, _, _ = _to_peak(clips, 3.0)
    moves = [
        int(n.duration * FPS) - int(o.duration * FPS) for o, n in zip(clips, after, strict=True)
    ]
    # Six beats spread over twenty photos: no five in a row give more than three of them.
    assert max(abs(sum(moves[i : i + 5])) for i in range(len(moves) - 4)) <= 3 * PERIOD * FPS


def test_a_peak_eight_seconds_away_leaves_the_cuts_as_they_were() -> None:
    clips = _photos()
    after, kinds, _ = _to_peak(clips, 8.0)
    assert after == _sung(clips, kinds, SongCues())


def test_videos_that_cannot_move_enough_leave_the_cuts_as_they_were() -> None:
    clips = [_clip(3.1, tail_reach=0.4, asset_id=f"a{i}") for i in range(40)]
    clips[5] = _clip(3.1, is_photo=True, asset_id="a5")
    for shift in (-3.0, 3.0):
        after, kinds, _ = _to_peak(clips, shift)
        assert after == _sung(clips, kinds, SongCues())


@pytest.mark.parametrize(("at", "shift"), [(1, 3.0), (39, -3.0)], ids=["start", "end"])
def test_a_moment_at_either_end_has_no_room_to_move_that_far(at: int, shift: float) -> None:
    clips = _photos()
    after, kinds, _ = _to_peak(clips, shift, at)
    assert after == _sung(clips, kinds, SongCues())


@pytest.mark.parametrize(("at", "shift"), [(4, 1.0), (36, -1.0)], ids=["near-start", "near-end"])
def test_a_moment_near_an_end_moves_as_far_as_its_photos_allow(at: int, shift: float) -> None:
    clips = _photos()
    after, kinds, peak = _to_peak(clips, shift, at)
    assert _moment_join(after, kinds, at) == pytest.approx(peak, abs=1.5 / FPS)
    assert abs(_length(after) - _length(clips)) <= PERIOD * FPS


def test_a_moment_that_shares_a_slot_takes_the_slots_join() -> None:
    clips = _photos()
    cells = (clips[_MOMENT], _clip(3.1, is_photo=True, asset_id="paired"))
    clips[_MOMENT] = replace(clips[_MOMENT], cells=cells)
    kinds = ["fade"] * 39
    beats = _beats(0.12, 400)
    peak = min(beats, key=lambda beat: abs(beat - _moment_join(clips, kinds) - 2.0))
    after = _sung(clips, kinds, SongCues(peak=peak, moment="paired"))
    assert _moment_join(after, kinds) == pytest.approx(peak, abs=1.5 / FPS)


@pytest.mark.parametrize("seed", range(60))
def test_reaching_a_peak_keeps_every_limit_of_every_shot(seed: int) -> None:
    rng = random.Random(seed)
    clips = [replace(c, asset_id=f"a{i}") for i, c in enumerate(_mixed_clips(seed))]
    kinds = (["cut", "fade"] * len(clips))[: len(clips) - 1]
    at = rng.randrange(1, len(clips))
    peak = _moment_join(clips, kinds, at) + rng.uniform(-4.0, 4.0)
    after = _sung(clips, kinds, SongCues(peak=peak, moment=f"a{at}"))
    assert [c.asset_id for c in after] == [c.asset_id for c in clips]
    assert abs(_length(after) - _length(clips)) <= PERIOD * FPS
    sides = ["cut", *kinds, "cut"]
    for index, (old, new) in enumerate(zip(clips, after, strict=True)):
        was, now = int(old.duration * FPS), int(new.duration * FPS)
        if old.is_title_screen or not (old.is_photo or old.tail_reach):
            assert new.duration == old.duration
        elif old.is_photo:
            edges = sum(edge_frames(kind, FADE) for kind in sides[index : index + 2])
            assert abs(now - was) <= PERIOD * FPS and now >= min(was, FPS + edges)
        else:
            assert was <= now <= was + int(0.15 * FPS)


@pytest.mark.parametrize("seed", range(40))
def test_with_no_peak_every_film_keeps_the_frames_it_had(seed: int) -> None:
    clips = [replace(c, asset_id=f"a{i}") for i, c in enumerate(_mixed_clips(seed))]
    kinds = (["cut", "fade"] * len(clips))[: len(clips) - 1]
    bars = tuple(0.12 + bar for bar in _bars())
    plain = _sung(clips, kinds, SongCues(bars=bars))
    assert _sung(clips, kinds, SongCues(bars=bars, moment="a2")) == plain
    assert _sung(clips, kinds, SongCues(bars=bars, peak=30.0)) == plain


# A quiet part from 30 to 40 s into the forty photographs: shots 10 to 12 of them.
_QUIET = (30.0, 40.0)


def _frames(clips: list[AssemblyClip]) -> list[int]:
    return [int(c.duration * FPS) for c in clips]


def _inside(clips: list[AssemblyClip], kinds: list[str], quiet: tuple[float, float]) -> list[int]:
    """The shots whose middle plays in the quiet part."""
    joins = [0.0, *join_frames(_frames(clips), kinds, FADE), float(_length(clips))]
    return [
        i for i in range(len(clips)) if quiet[0] <= (joins[i] + joins[i + 1]) / 2 / FPS < quiet[1]
    ]


def _breathing(
    clips: list[AssemblyClip], quiet: tuple[float, float] = _QUIET, **cues
) -> tuple[list[AssemblyClip], list[AssemblyClip], list[str]]:
    """The film without and with its song's quiet part."""
    kinds = ["cut"] * (len(clips) - 1)
    plain = _sung(clips, kinds, SongCues(**cues))
    return plain, _sung(clips, kinds, SongCues(quiet=quiet, **cues)), kinds


def test_photos_in_the_quiet_part_hold_longer_and_the_others_pay() -> None:
    clips = _photos()
    plain, quiet, kinds = _breathing(clips)
    inside = _inside(plain, kinds, _QUIET)
    gained = [_frames(quiet)[i] - _frames(plain)[i] for i in inside]
    assert sum(gained) >= 2 * PERIOD * FPS
    assert min(gained) >= 0
    assert abs(_length(quiet) - _length(clips)) <= PERIOD * FPS
    for old, new in zip(_frames(clips), _frames(quiet), strict=True):
        assert abs(new - old) <= PERIOD * FPS
    on_beat = _beats(0.12, 400)
    assert _on(_frames(quiet), kinds, on_beat) == _on(_frames(plain), kinds, on_beat)


def test_the_payment_is_spread_over_the_photos_around_the_quiet_part() -> None:
    plain, quiet, kinds = _breathing(_photos())
    moves = [n - o for o, n in zip(_frames(plain), _frames(quiet), strict=True)]
    outside = [m for i, m in enumerate(moves) if i not in _inside(plain, kinds, _QUIET)]
    assert max(abs(sum(outside[i : i + 5])) for i in range(len(outside) - 4)) <= 2 * PERIOD * FPS


def test_a_quiet_part_full_of_videos_changes_nothing() -> None:
    clips = _photos()
    for i in range(8, 16):
        clips[i] = _clip(3.1, tail_reach=0.4, asset_id=f"a{i}")
    plain, quiet, _ = _breathing(clips)
    assert quiet == plain


@pytest.mark.parametrize("quiet_part", [(0.0, 8.0), (115.0, 140.0)], ids=["opening", "ending"])
def test_a_quiet_part_at_an_edge_of_the_film_keeps_every_limit(quiet_part) -> None:
    clips = _photos()
    plain, quiet, kinds = _breathing(clips, quiet_part)
    inside = _inside(plain, kinds, quiet_part)
    assert sum(_frames(quiet)[i] - _frames(plain)[i] for i in inside) > 0
    assert abs(_length(quiet) - _length(clips)) <= PERIOD * FPS
    for old, new in zip(_frames(clips), _frames(quiet), strict=True):
        assert abs(new - old) <= PERIOD * FPS


def test_photos_that_already_hold_long_in_the_quiet_part_are_left_alone() -> None:
    clips = _photos()
    for i in range(8, 16):
        clips[i] = _clip(4.6, is_photo=True, asset_id=f"a{i}")
    plain, quiet, _ = _breathing(clips)
    assert quiet == plain


def test_the_moment_stays_on_the_peak_when_the_quiet_part_leads_to_it() -> None:
    clips = _photos()
    kinds = ["cut"] * 39
    beats = _beats(0.12, 400)
    peak = min(beats, key=lambda beat: abs(beat - _moment_join(clips, kinds) - 1.0))
    part = (peak - 10.0, peak)
    plain, quiet, kinds = _breathing(clips, part, peak=peak, moment=f"a{_MOMENT}")
    assert _moment_join(quiet, kinds) == pytest.approx(peak, abs=1.5 / FPS)
    inside = _inside(plain, kinds, part)
    assert sum(_frames(quiet)[i] - _frames(plain)[i] for i in inside) > 0
    assert abs(_length(quiet) - _length(clips)) <= PERIOD * FPS


@pytest.mark.parametrize("seed", range(80))
def test_a_quiet_part_keeps_every_limit_of_every_shot(seed: int) -> None:
    rng = random.Random(seed)
    clips = [replace(c, asset_id=f"a{i}") for i, c in enumerate(_mixed_clips(seed))]
    kinds = (["cut", "fade"] * len(clips))[: len(clips) - 1]
    start = rng.uniform(0.0, sum(c.duration for c in clips))
    at = rng.randrange(1, len(clips))
    cues = {"peak": _moment_join(clips, kinds, at) + rng.uniform(-3, 3), "moment": f"a{at}"}
    plain = _sung(clips, kinds, SongCues(**cues))
    after = _sung(clips, kinds, SongCues(quiet=(start, start + rng.uniform(4, 20)), **cues))
    assert abs(_length(after) - _length(clips)) <= PERIOD * FPS
    on_beat = _beats(0.12, 400)
    assert _on(_frames(after), kinds, on_beat) >= _on(_frames(plain), kinds, on_beat)
    if _moment_join(plain, kinds, at) == pytest.approx(cues["peak"], abs=0.3):
        assert _moment_join(after, kinds, at) == pytest.approx(
            _moment_join(plain, kinds, at), abs=1.5 / FPS
        )
    sides = ["cut", *kinds, "cut"]
    for index, (old, base, new) in enumerate(zip(clips, plain, after, strict=True)):
        was, now = int(old.duration * FPS), int(new.duration * FPS)
        if old.is_photo and not old.is_title_screen:
            edges = sum(edge_frames(kind, FADE) for kind in sides[index : index + 2])
            assert abs(now - was) <= PERIOD * FPS and now >= min(was, FPS + edges)
        else:
            assert new.duration == base.duration
