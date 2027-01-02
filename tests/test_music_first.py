"""A film's music is made before it is drawn, and its beats reach the render (#2473)."""

from __future__ import annotations

import json
import subprocess
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.song_map import Bar, Section, SongMap, song_peak
from immich_memories.generate import GenerationError, generate_memory
from immich_memories.generate_music import MusicSelection
from immich_memories.generate_music_first import FilmMusic, make_film_music
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.song_cues import SongCues
from immich_memories.processing.timeline_preview import PlannedLayout
from tests.test_generate_coverage import TestGenerateMemoryRun as _GenerationHarness


def _run(tmp_path: Path, monkeypatch, music: FilmMusic | None, *, deferred: bool = False):
    helper = _GenerationHarness()
    params = helper._make_params(tmp_path, no_music=False)
    patches, _, _ = helper._patch_inner_deps(tmp_path)
    events: list[str] = []
    rendered: list = []

    def make(*_args, **_kwargs):
        events.append("music")
        return music

    def render(params, *_args, **_kwargs):
        events.append("render")
        rendered.append(params)
        raise GenerationError("stop at render")

    async def release(**_kwargs):
        return None

    # WHY: model release, music and the render are the run's device and media boundaries;
    # this checks only their order and what reaches the render.
    monkeypatch.setattr("immich_memories.local_inference.local_models.release", release)
    # WHY: see above; the music is a recorded stand-in.
    monkeypatch.setattr("immich_memories.generate.make_film_music", make)
    # WHY: see above; the render stops the run once it has seen its params.
    monkeypatch.setattr("immich_memories.generate_render.render_base", render)
    with ExitStack() as stack:
        mocks = {name: stack.enter_context(p) for name, p in patches.items()}
        with pytest.raises(GenerationError, match="stop at render"):
            generate_memory(
                params, run_tracker=mocks["tracker"].return_value, defer_finalization=deferred
            )
    return events, rendered[0]


@pytest.mark.usefixtures("effects_on")
def test_the_music_is_made_before_the_film_is_drawn_and_its_beats_reach_the_render(
    tmp_path, monkeypatch
):
    music = FilmMusic(
        MusicSelection(tmp_path / "track.wav"),
        beats=(0.5, 1.0, 1.5),
        period=0.5,
        cues=SongCues(bars=(0.5, 2.5)),
    )
    events, rendered = _run(tmp_path, monkeypatch, music)
    assert events == ["music", "render"]
    assert rendered.beat_times == (0.5, 1.0, 1.5)
    assert rendered.beat_period == 0.5
    assert rendered.song_cues == SongCues(bars=(0.5, 2.5))


def test_music_without_a_beat_leaves_the_cuts_where_they_are(tmp_path, monkeypatch):
    events, rendered = _run(tmp_path, monkeypatch, FilmMusic(MusicSelection(None)))
    assert events == ["music", "render"]
    assert rendered.beat_times == ()


def test_a_worker_never_makes_music_it_only_draws_the_film(tmp_path, monkeypatch):
    events, rendered = _run(tmp_path, monkeypatch, None, deferred=True)
    assert events == ["render"]


def _click_track(path: Path, bpm: float = 120.0, seconds: float = 30.0) -> Path:
    rate = 48_000
    rng = np.random.default_rng(1)
    mono = 0.02 * rng.standard_normal(int(seconds * rate)).astype(np.float32)
    for beat in np.arange(0.25, seconds, 60.0 / bpm):
        start = int(beat * rate)
        mono[start : start + 480] += (np.hanning(480) * np.sign(rng.standard_normal(480))).astype(
            np.float32
        )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "-",
         "-c:a", "pcm_s16le", str(path)],
        input=mono.tobytes(), check=True,
    )  # fmt: skip
    return path


def test_a_chosen_track_is_read_for_its_beats(tmp_path, monkeypatch):
    helper = _GenerationHarness()
    track = _click_track(tmp_path / "clicks.wav")
    params = helper._make_params(tmp_path, no_music=False)
    params.music_path = track
    # WHY: laying out the film needs a whole frozen run; the track is what is read here.
    monkeypatch.setattr(
        "immich_memories.generate_music_first.planned_film", lambda *_: ((), 20.0, 30.0, 19.0, None)
    )

    music = make_film_music(params, tmp_path)

    assert music is not None
    assert music.selection.path == track
    assert music.period == pytest.approx(0.5, abs=0.01)
    assert music.beats[0] == pytest.approx(0.25, abs=1 / 30)


def _music_for_a_film_of(seconds: float, track: Path, tmp_path: Path, monkeypatch) -> FilmMusic:
    params = _GenerationHarness()._make_params(tmp_path, no_music=False)
    params.music_path = track
    # WHY: laying out the film needs a whole frozen run; the track is what is read here.
    monkeypatch.setattr(
        "immich_memories.generate_music_first.planned_film",
        lambda *_: ((), seconds, 30.0, seconds, None),
    )
    music = make_film_music(params, tmp_path)
    assert music is not None
    return music


def test_a_chosen_song_shorter_than_the_film_keeps_its_beat_to_the_end(tmp_path, monkeypatch):
    # A length that is no whole number of beats: played again from its start, it falls out of step.
    track = _click_track(tmp_path / "clicks.wav", seconds=30.3)
    before = track.read_bytes()

    music = _music_for_a_film_of(70.0, track, tmp_path, monkeypatch)

    second_half = [beat for beat in music.beats if 35 < beat < 70]
    assert len(second_half) >= 65
    steps = (np.array(second_half) - 0.25) / 0.5
    assert np.abs(steps - np.round(steps)).max() * 0.5 < 1 / 30
    assert track.read_bytes() == before


def test_a_chosen_song_that_lasts_the_film_stays_as_it_is(tmp_path, monkeypatch):
    """Also when it ends quietly: a song from the library would leave before that."""
    track = _click_track(tmp_path / "clicks.wav", seconds=30.0)
    quiet_end = tmp_path / "quiet-end.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(track), "-af",
         "volume=0.1:enable='gt(t,15)'", str(quiet_end)],
        check=True,
    )  # fmt: skip

    music = _music_for_a_film_of(25.0, quiet_end, tmp_path, monkeypatch)

    assert music.selection.path == quiet_end


def test_a_film_that_cannot_be_laid_out_gets_its_music_after_the_render(tmp_path, monkeypatch):
    helper = _GenerationHarness()
    params = helper._make_params(tmp_path, no_music=False)

    def unreadable(*_args):
        raise KeyError("timing")

    # WHY: a layout that fails is the case under test.
    monkeypatch.setattr("immich_memories.generate_music_first.planned_film", unreadable)
    assert make_film_music(params, tmp_path) is None


def test_the_song_is_shaped_to_the_films_own_length_not_the_room_left_for_its_beat(
    tmp_path, monkeypatch
):
    params = _GenerationHarness()._make_params(tmp_path, no_music=False)
    asked: dict[str, float] = {}

    def resolve(**kwargs):
        asked.update(kwargs)
        return MusicSelection(None)

    # WHY: laying out the film needs a whole frozen run; the lengths handed on are under test.
    monkeypatch.setattr(
        "immich_memories.generate_music_first.planned_film", lambda *_: ((), 61.8, 30.0, 60.0, None)
    )
    monkeypatch.setattr("immich_memories.generate_music.resolve_music", resolve)

    make_film_music(params, tmp_path)

    assert (asked["video_duration"], asked["planned_seconds"]) == (pytest.approx(63.8), 60.0)


def _map_beside(
    track: Path,
    *,
    confirmed: bool,
    bars: tuple[float, ...],
    audio: str = "",
    sections: tuple[Section, ...] = (),
) -> None:
    """The record the music pipeline leaves beside a generated song."""
    mapped = SongMap(
        "score",
        120.0,
        "4/4",
        (0.25, 0.75),
        tuple(Bar(n + 1, at, "4/4") for n, at in enumerate(bars)),
        sections=sections,
        downbeat_confirmed=confirmed,
    )
    record = {"audio": audio or track.name, "map": asdict(mapped)}
    (track.parent / "song_map_v0.json").write_text(json.dumps(record), encoding="utf-8")


def _cues_of(
    tmp_path: Path, monkeypatch, track: Path, layout: PlannedLayout | None = None
) -> SongCues:
    params = _GenerationHarness()._make_params(tmp_path, no_music=False)
    params.music_path = track
    seconds = layout.seconds if layout else 19.0
    # WHY: laying out the film needs a whole frozen run; the track and its map are read here.
    monkeypatch.setattr(
        "immich_memories.generate_music_first.planned_film",
        lambda *_: ((), seconds + 1, 30.0, seconds, layout),
    )
    music = make_film_music(params, tmp_path)
    assert music is not None
    return music.cues


@pytest.mark.parametrize(
    ("cards", "chapters"),
    [
        ({"a": 9.0, "b": 19.0}, (("a", 8.0), ("b", 20.0))),
        ({"a": 35.0}, ()),
        ({"a": 1.0, "b": 13.0, "c": 19.0}, (("a", 8.0), ("b", 20.0))),
    ],
    ids=["nearby", "too-far", "nearest-unused"],
)
@pytest.mark.usefixtures("effects_on")
def test_chapter_cards_take_the_nearest_unused_section_start(
    tmp_path, monkeypatch, cards, chapters
):
    track = _click_track(tmp_path / "song.wav", seconds=45.0)
    _map_beside(
        track,
        confirmed=False,
        bars=(),
        sections=(
            Section("intro", 0.0, 8.0, confirmed=True),
            Section("verse", 8.0, 19.0, confirmed=True),
            Section("break", 19.0, 20.0, confirmed=False),
            Section("chorus", 20.0, 45.0, confirmed=True),
        ),
    )
    layout = PlannedLayout({}, 0.0, 0.0, 40.0, cards=cards)

    assert _cues_of(tmp_path, monkeypatch, track, layout).chapters == chapters


@pytest.mark.usefixtures("effects_on")
def test_a_song_with_a_confirmed_downbeat_gives_the_film_its_bar_lines(tmp_path, monkeypatch):
    track = _click_track(tmp_path / "song.wav")
    # The score's first bar opens before the file does: the map holds it at 0.
    _map_beside(track, confirmed=True, bars=(0.0, 1.75, 3.75))
    assert _cues_of(tmp_path, monkeypatch, track) == SongCues(bars=(1.75, 3.75))


def test_classic_keeps_beats_without_dynamic_pacing_locally_and_on_a_worker(tmp_path):
    from immich_memories.generate_settings import build_assembly_settings
    from immich_memories.processing.remote_render_plan import build_render_request
    from tests.test_remote_render_waits import manual_params

    params = manual_params(tmp_path)
    params.music_path = _click_track(tmp_path / "song.wav")
    _map_beside(
        params.music_path,
        confirmed=True,
        bars=(0.0, 1.75, 3.75),
        sections=(Section("chorus", 1.75, 3.75, confirmed=True),),
    )
    music = make_film_music(params, tmp_path)
    assert music and music.beats == (0.25, 0.75)
    params.beat_times, params.beat_period, params.song_cues = music.beats, music.period, music.cues
    local = build_assembly_settings(params, [])
    request = build_render_request(params)
    assert local.beat_times == music.beats
    assert request["plan"]["beats"] == list(music.beats)
    assert "effects" not in request
    assert request["titles"]["fade_color"] == "white"
    assert local.song_cues == SongCues()
    assert not any(request["plan"]["song_cues"].values())


def test_the_film_cuts_on_the_confirmed_scores_beats(tmp_path, monkeypatch):
    track = _click_track(tmp_path / "song.wav", bpm=100.0)
    _map_beside(track, confirmed=True, bars=(0.0, 1.75, 3.75))

    music = _music_for_a_film_of(20.0, track, tmp_path, monkeypatch)

    assert music.beats == (0.25, 0.75)
    assert music.period == 0.5


@pytest.mark.parametrize(
    "written",
    [
        {"confirmed": False, "bars": (1.75, 3.75)},
        {"confirmed": True, "bars": ()},
        {"confirmed": True, "bars": (1.75,), "audio": "another_take.wav"},
        None,
    ],
    ids=["downbeat-unconfirmed", "no-bars", "map-of-another-song", "no-map"],
)
@pytest.mark.usefixtures("effects_on")
def test_a_song_without_a_trustworthy_bar_map_gives_no_bar_lines(tmp_path, monkeypatch, written):
    track = _click_track(tmp_path / "song.wav")
    if written is not None:
        _map_beside(track, **written)
    assert _cues_of(tmp_path, monkeypatch, track) == SongCues()


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"audio": "song.wav", "map": null}',
        "[]",
        '{"audio": "song.wav", "map": {"sections": [{"confirmed": true}]}}',
    ],
)
@pytest.mark.usefixtures("effects_on")
def test_an_unreadable_map_costs_only_the_bar_lines(tmp_path, monkeypatch, content):
    track = _click_track(tmp_path / "song.wav")
    (tmp_path / "song_map_v0.json").write_text(content, encoding="utf-8")
    layout = PlannedLayout({}, 0.0, 0.0, 19.0, cards={"a": 9.0})
    assert _cues_of(tmp_path, monkeypatch, track, layout) == SongCues()


def _record(track: Path, *, sure: bool = True) -> None:
    _map_beside(
        track,
        confirmed=False,
        bars=(),
        sections=(
            Section("verse", 11.0, 14.0, confirmed=sure),
            Section("chorus", 14.0, 20.0, confirmed=False),
            Section("Chorus", 22.0, 30.0, confirmed=sure),
            Section("chorus", 90.0, 99.0, confirmed=True),
        ),
    )


def test_the_confirmed_chorus_near_the_plan_is_the_peak(tmp_path):
    track = tmp_path / "song.wav"
    _record(track)
    assert song_peak(track, 25.0) == 22.0
    # The chorus at 14 s is nearer, but the song was not heard playing it there.
    assert song_peak(track, 17.0) == 22.0
    assert song_peak(track, 50.0) is None
    assert song_peak(tmp_path / "other.wav", 25.0) is None


@pytest.mark.parametrize(
    ("sure", "cues"),
    [
        (True, SongCues(peak=22.0, moment="a5", chorus=((22.0, 30.0), (90.0, 99.0)))),
        (False, SongCues(chorus=((90.0, 99.0),))),
    ],
    ids=["chorus found", "chorus not found for sure"],
)
@pytest.mark.usefixtures("effects_on")
def test_the_cut_aims_the_biggest_moment_only_at_a_peak_that_is_there(
    tmp_path, monkeypatch, sure, cues
):
    track = _click_track(tmp_path / "song.wav", seconds=45.0)
    _record(track, sure=sure)
    clips = tuple(AssemblyClip(Path(), 4.0, asset_id=f"a{i}", is_photo=True) for i in range(10))
    # "b" has 16 s on screen, more than any other story, and opens with a5.
    carriers = [{"asset_id": f"a{i}", "story_episode": s} for i, s in enumerate("aaaccbbbbd")]
    (tmp_path / "plan.private.json").write_text(json.dumps({"carriers": carriers}))
    params = _GenerationHarness()._make_params(tmp_path, no_music=False)
    params.music_path, params.editorial_attempt_dir = track, tmp_path
    layout = PlannedLayout(
        {f"a{i}": 4.0 * i for i in range(10)}, 0.0, 0.0, 40.0, cards={"a5": 18.0, "a6": 22.0}
    )
    # WHY: laying out the film needs a whole frozen run; the plan, track and its map are read here.
    monkeypatch.setattr(
        "immich_memories.generate_music_first.planned_film",
        lambda *_: (clips, 41.0, 30.0, 40.0, layout),
    )

    music = make_film_music(params, tmp_path)

    assert music.cues == cues


@pytest.mark.usefixtures("effects_on")
def test_the_render_gets_the_quiet_stretches_and_only_confirmed_choruses(tmp_path, monkeypatch):
    from immich_memories.audio.song_map import note_quiet

    track = _click_track(tmp_path / "song.wav")
    _map_beside(
        track,
        confirmed=False,
        bars=(),
        sections=(
            Section("verse", 0.0, 5.0, confirmed=True),
            Section("chorus", 5.0, 10.0, confirmed=False),
            Section("Last Chorus", 18.0, 24.0, confirmed=True),
        ),
    )
    note_quiet(track, ((12.0, 18.0),))

    cues = _cues_of(tmp_path, monkeypatch, track)

    assert cues.quiet == ((12.0, 18.0),)
    assert cues.chorus == ((18.0, 24.0),)


@pytest.mark.usefixtures("effects_on")
def test_a_long_song_gives_both_renderers_the_first_hundred_stretches_of_each_kind(
    tmp_path, monkeypatch
):
    from immich_memories.audio.song_map import note_quiet

    track = _click_track(tmp_path / "song.wav")
    quiet = tuple((i * 2.0, i * 2.0 + 1) for i in range(101))
    chorus = tuple((end, end + 1) for _, end in quiet)
    _map_beside(
        track,
        confirmed=True,
        bars=(),
        sections=tuple(Section("chorus", start, end, confirmed=True) for start, end in chorus),
    )
    note_quiet(track, quiet)
    cues = _cues_of(tmp_path, monkeypatch, track)

    assert cues.quiet == quiet[:100]
    assert cues.chorus == chorus[:100]
