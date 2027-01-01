"""Bundled music is the fallback when no generator is configured (#308).

Without it, the recommended Docker/NAS path produces clips, a title card and
silence, because ACE-Step and MusicGen both need a GPU or a separate server.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from immich_memories.audio.bundled_music import bundled_track_for_mood
from immich_memories.audio.mixer import get_audio_duration
from immich_memories.audio.song_map import (
    Bar,
    Section,
    SongMap,
    confirmed_bar_lines,
    mapped_beats,
    song_peak,
)
from immich_memories.config.loader import Config
from immich_memories.generate_music import MusicSelection
from immich_memories.processing.assembly_config import AssemblyClip
from tests.test_song_map import melody, play


@pytest.fixture
def library(tmp_path):
    """A stand-in for the installed music package, laid out one folder per mood."""
    for mood, names in (("calm", ("a", "b")), ("happy", ("c",))):
        folder = tmp_path / mood
        folder.mkdir()
        for name in names:
            (folder / f"{mood}_{name}.opus").write_bytes(b"")
    return tmp_path


def test_picks_a_track_matching_the_mood(library):
    track = bundled_track_for_mood("calm", library=library)

    assert track is not None
    assert track.parent.name == "calm"


def test_falls_back_to_any_mood_rather_than_returning_silence(library):
    """A mood with no bundled folder should still get music, not nothing."""
    track = bundled_track_for_mood("dramatic", library=library)

    assert track is not None


def test_repeated_calls_do_not_always_return_the_same_track(library):
    chosen = {bundled_track_for_mood("calm", library=library) for _ in range(30)}

    assert len(chosen) > 1


def test_returns_nothing_when_the_package_is_not_installed(tmp_path):
    assert bundled_track_for_mood("calm", library=tmp_path / "absent") is None


def test_resolve_music_uses_the_bundle_when_no_backend_is_configured(library):
    from immich_memories.generate_music import resolve_music

    config = Config()
    config.ace_step.enabled = False
    config.musicgen.enabled = False

    chosen = resolve_music(
        config=config,
        music_path=None,
        no_music=False,
        assembly_clips=[],
        run_output_dir=library,
        memory_type=None,
        bundled_library=library,
        transition_overlap=0.0,
    )

    assert chosen.path is not None


def test_no_music_still_means_no_music(library):
    from immich_memories.generate_music import resolve_music

    chosen = resolve_music(
        config=Config(),
        music_path=None,
        no_music=True,
        assembly_clips=[],
        run_output_dir=library,
        memory_type=None,
        bundled_library=library,
        transition_overlap=0.0,
    )

    assert chosen.path is None


def test_a_missing_explicit_track_is_not_silently_replaced(library, tmp_path):
    """A typo in --music should fail loudly, not quietly play something else."""
    from immich_memories.generate_music import resolve_music

    chosen = resolve_music(
        config=Config(),
        music_path=tmp_path / "typo.mp3",
        no_music=False,
        assembly_clips=[],
        run_output_dir=library,
        memory_type=None,
        bundled_library=library,
        transition_overlap=0.0,
    )

    assert chosen.path is None


def test_bundled_music_is_mastered_before_use(library, tmp_path):
    """Bundled and generated tracks get the tilt and loudness target; user files do not."""
    from immich_memories.generate_music import resolve_music

    seen: list[Path] = []

    # WHY: replaces the FFmpeg mastering pass; the routing is what is under test.
    def _fake_master(source: Path, destination: Path) -> Path:
        seen.append(source)
        return destination

    import immich_memories.audio.mastering as mastering

    original = mastering.master_music_track
    mastering.master_music_track = _fake_master
    try:
        config = Config()
        config.ace_step.enabled = False
        config.musicgen.enabled = False
        resolve_music(
            config=config,
            music_path=None,
            no_music=False,
            assembly_clips=[],
            run_output_dir=tmp_path,
            memory_type=None,
            bundled_library=library,
            transition_overlap=0.0,
        )
    finally:
        mastering.master_music_track = original

    assert seen, "bundled music should be mastered"


@pytest.fixture
def mapped_library(tmp_path):
    root = tmp_path / "library"
    (root / "calm").mkdir(parents=True)
    play(root / "calm" / "reeds.wav", melody(12))
    song = SongMap(
        "score",
        120,
        "4/4",
        tuple(n / 2 for n in range(48)),
        tuple(Bar(n + 1, n * 2.0, "4/4") for n in range(12)),
        sections=(
            Section("verse", 0.0, 12.0, confirmed=True),
            Section("chorus", 12.0, 16.0, confirmed=True),
            Section("break", 16.0, 24.0, confirmed=False),
        ),
        downbeat_confirmed=True,
    )
    (root / "maps.json").write_text(json.dumps({"tracks": {"calm/reeds.wav": asdict(song)}}))
    return root


def _library_song(root: Path, seconds: float, *, own: bool = False) -> MusicSelection:
    from immich_memories.generate_music import resolve_music

    config = Config()
    config.ace_step.enabled = False
    config.musicgen.enabled = False
    if own:
        config.audio.local_music_dir = str(root)
    selection = resolve_music(
        config=config,
        music_path=None,
        no_music=False,
        assembly_clips=[],
        run_output_dir=root.parent / "run",
        memory_type=None,
        bundled_library=root.parent / "absent" if own else root,
        transition_overlap=0.0,
        video_duration=seconds,
    )
    assert selection.path is not None and selection.path.is_file()
    track = selection.looped.path if selection.looped else root / "calm" / "reeds.wav"
    assert selection.path != track
    assert get_audio_duration(selection.path) == pytest.approx(
        get_audio_duration(track), abs=1 / 30
    )
    return selection


@pytest.mark.parametrize("own", [False, True])
def test_a_library_tracks_bar_lines_reach_the_mastered_song(mapped_library, own):
    selection = _library_song(mapped_library, 20.0, own=own)

    assert confirmed_bar_lines(selection.path) == tuple(range(2, 24, 2))
    record = json.loads((selection.path.parent / "song_map_vlib.json").read_text())
    assert record["score"] is None
    assert record["evidence"] == {"source": "library"}


@pytest.mark.parametrize(
    "contents", [None, "{", '{"tracks": []}', '{"tracks":{"calm/reeds.wav":{"bars":false}}}']
)
def test_a_missing_or_unreadable_map_still_plays_the_track(mapped_library, contents):
    maps = mapped_library / "maps.json"
    if contents is None:
        maps.unlink()
    else:
        maps.write_text(contents)

    selection = _library_song(mapped_library, 20.0)

    assert confirmed_bar_lines(selection.path) == ()
    assert not (selection.path.parent / "song_map_vlib.json").exists()


def test_library_bars_and_beats_keep_time_across_both_seams(mapped_library):
    # End between beats, as the seam can move a few samples either way.
    selection = _library_song(mapped_library, 55.25)

    lines = confirmed_bar_lines(selection.path)
    assert lines == pytest.approx(tuple(range(2, 55, 2)), abs=1 / 30)
    beats, period = mapped_beats(selection.path)
    assert period == 0.5
    assert beats == pytest.approx(tuple(n / 2 for n in range(111)), abs=1 / 30)
    record = json.loads((selection.path.parent / "song_map_vlib.json").read_text())
    assert [bar["number"] for bar in record["map"]["bars"]] == list(range(1, len(lines) + 2))


def test_a_chorus_returns_where_the_track_repeats(mapped_library):
    selection = _library_song(mapped_library, 55.0)

    assert song_peak(selection.path, 12.0) == 12.0
    start, end = selection.looped.loop
    again = 12.0 + end - start
    assert song_peak(selection.path, again) == pytest.approx(again)
    record = json.loads((selection.path.parent / "song_map_vlib.json").read_text())
    sections = record["map"]["sections"]
    assert [s["end"] for s in sections] == [s["start"] for s in sections[1:]] + [55.0]
    assert all(s["confirmed"] == (s["name"] != "break") for s in sections)


def _emotional_clips(emotion, tmp_path):
    from immich_memories.processing.assembly_config import AssemblyClip

    return [
        AssemblyClip(path=tmp_path / f"clip{i}.mp4", duration=3.0, llm_emotion=emotion)
        for i in range(3)
    ]


def _bundled_choice(clips, library, tmp_path, monkeypatch):
    from immich_memories.generate_music import resolve_music

    # WHY: replaces the FFmpeg mastering pass so the pick keeps its folder.
    monkeypatch.setattr(
        "immich_memories.audio.mastering.master_music_track", lambda source, _dest: source
    )
    config = Config()
    config.ace_step.enabled = False
    config.musicgen.enabled = False
    return resolve_music(
        config=config,
        music_path=None,
        no_music=False,
        assembly_clips=clips,
        run_output_dir=tmp_path,
        memory_type=None,
        bundled_library=library,
        transition_overlap=0.0,
    ).path


def _film(tmp_path, *, photos: bool):
    from immich_memories.processing.assembly_config import AssemblyClip

    return [
        AssemblyClip(path=tmp_path / f"clip{i}.mp4", duration=3.0, is_photo=photos)
        for i in range(6)
    ]


@pytest.mark.parametrize(("looks", "folder"), [(0.65, "happy"), (0.0, "calm"), (None, "happy")])
def test_the_films_own_mood_picks_the_bundled_folder(library, tmp_path, monkeypatch, looks, folder):
    """With no text model the film's pictures choose the mood (#2471): a lively film is not
    served from the calm folder, a still one is, and one nobody could read gets the middle.

    Asserted over repeats because a mood-blind pick would land in the right
    folder by chance often enough to pass a single draw.
    """
    # WHY: the encoder that reads the pictures is a download.
    monkeypatch.setattr(
        "immich_memories.audio.text_mood.liveliness_of",
        lambda *_: {} if looks is None else {"shot": None},
    )
    monkeypatch.setattr("immich_memories.audio.text_mood.film_energy", lambda *_: looks)
    clips = _film(tmp_path, photos=True)

    folders = {
        _bundled_choice(clips, library, tmp_path, monkeypatch).parent.name for _ in range(30)
    }

    assert folders == {folder}


@pytest.mark.parametrize(
    ("emotion", "folder"),
    [
        # The vocabulary the analysis prompt asks the vision LLM for.
        ("happy", "happy"),
        ("calm", "calm"),
        ("excited", "energetic"),
        ("playful", "happy"),
        ("joyful", "happy"),
        ("peaceful", "calm"),
        # Families with no folder of their own borrow the closest that has one.
        ("romantic", "tender"),
        ("wistful", "nostalgic"),
    ],
)
def test_every_emotion_the_prompt_asks_for_reaches_a_shipped_folder(tmp_path, emotion, folder):
    """A vocabulary drift here is what left all five folders unreachable."""
    from immich_memories.processing.scaling_utilities import aggregate_mood_from_clips

    shipped = tmp_path / "shipped"
    for name in ("calm", "energetic", "happy", "nostalgic", "tender"):
        (shipped / name).mkdir(parents=True)
        (shipped / name / f"{name}.opus").write_bytes(b"")
    mood = aggregate_mood_from_clips(_emotional_clips(emotion, tmp_path))

    # Repeated because a mood with no folder falls to the flat pool, which would
    # land on the right one by chance once in five.
    folders = {bundled_track_for_mood(mood, library=shipped).parent.name for _ in range(20)}

    assert folders == {folder}


def test_a_user_supplied_track_is_left_alone(library, tmp_path):
    from immich_memories.generate_music import resolve_music

    theirs = tmp_path / "mine.mp3"
    theirs.write_bytes(b"")

    chosen = resolve_music(
        config=Config(),
        music_path=theirs,
        no_music=False,
        assembly_clips=[],
        run_output_dir=tmp_path,
        memory_type=None,
        bundled_library=library,
        transition_overlap=0.0,
    )

    assert chosen.path == theirs


def test_the_default_source_keeps_todays_precedence(library, monkeypatch):
    """Omitting the source must behave exactly as before — the CLI depends on it."""
    from immich_memories.generate_music import resolve_music

    config = Config()
    config.musicgen.enabled = True

    asked = []

    # WHY: stands in for the model server; records that generation was preferred.
    monkeypatch.setattr(
        "immich_memories.generate_music.auto_generate_music",
        lambda *_a, **_k: asked.append(True) or None,
    )

    resolve_music(
        config=config,
        music_path=None,
        no_music=False,
        assembly_clips=[],
        run_output_dir=library,
        memory_type=None,
        bundled_library=library,
        transition_overlap=0.0,
    )

    assert asked == [True]


def _resolved(clips, library, tmp_path, monkeypatch) -> Path:
    from immich_memories.generate_music import resolve_music

    config = Config()
    config.ace_step.enabled = False
    config.musicgen.enabled = False
    # WHY: mastering is FFmpeg work on files that hold no sound here; the pick is what is checked.
    monkeypatch.setattr("immich_memories.generate_music._master", lambda track, _directory: track)
    return resolve_music(
        config=config,
        music_path=None,
        no_music=False,
        assembly_clips=clips,
        run_output_dir=tmp_path,
        memory_type="year_in_review",
        bundled_library=library,
        transition_overlap=0.0,
    ).path


def test_the_same_film_gets_the_same_track_and_other_films_get_others(tmp_path, monkeypatch):
    library = tmp_path / "library"
    (library / "calm").mkdir(parents=True)
    for n in range(12):
        (library / "calm" / f"{n:02}.opus").write_bytes(b"")

    def film(number: int):
        return [
            AssemblyClip(tmp_path / "x.mp4", 4.0, asset_id=f"film-{number}-{shot}", is_photo=True)
            for shot in range(5)
        ]

    again = {_resolved(film(1), library, tmp_path, monkeypatch) for _ in range(10)}
    others = {_resolved(film(n), library, tmp_path, monkeypatch) for n in range(10)}

    assert len(again) == 1
    assert len(others) > 3
