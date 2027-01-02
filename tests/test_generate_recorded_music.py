"""A film on its own recordings is planned on what was recorded there, before it is drawn."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from immich_memories.api.models import AssetType
from immich_memories.audio.recorded_soundtrack import Recording
from immich_memories.config import Config
from immich_memories.generate_recorded_music import RecordedMusic, recorded_beats, recorded_music
from immich_memories.speech.models import SpeechRegion

_NOON = datetime(2024, 5, 4, 12, tzinfo=UTC)
_LENGTHS = {"shown": 20.0, "unseen": 30.0, "edited": 60.0, "excluded": 60.0}


def _asset(name: str, minute: float, kind: AssetType = AssetType.VIDEO):
    return SimpleNamespace(
        id=name,
        type=kind,
        local_taken_at=_NOON + timedelta(minutes=minute),
        original_file_name="nice edit.mp4" if name == "edited" else "IMG_0001.MOV",
        is_favorite=False,
        exif_info=None,
        visibility="timeline",
        is_archived=False,
        is_trashed=False,
    )


class _Library:
    """An Immich with four videos of that day."""

    def __init__(self, sound):
        self.sound, self.fetched, self.broken = sound, [], {}
        self.videos = [
            _asset("shown", 0),
            _asset("edited", 119),
            _asset("excluded", 120),
            _asset("unseen", 125),
        ]

    def get_videos_for_date_range(self, window):
        assert window.start.date() == _NOON.date()
        return self.videos

    def download_playback(self, asset_id, path):
        self.fetched.append(asset_id)
        if self.broken.get(asset_id) == "gone":
            raise OSError("404")
        shutil.copy(self.broken.get(asset_id, self.sound), path)
        return path


@pytest.fixture
def film(tmp_path, monkeypatch):
    """Two photos, a video and two photos two hours later, all of them of a stage."""
    sound = tmp_path / "sound.wav"
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", str(sound)]
    subprocess.run(command, check=True)
    library = _Library(sound)

    # The real detector doesn't hear a test tone as music.
    def heard(self, audio, rate):
        return [SpeechRegion(0.0, _LENGTHS[library.fetched[-1]])]

    monkeypatch.setattr(
        "immich_memories.speech.fireredvad.FireRedSpeechDetector.music_stretches", heard
    )
    photo = AssetType.IMAGE
    assets = [_asset("p1", -1, photo), library.videos[0], _asset("p2", 1, photo)]
    assets += [_asset("p3", 121, photo), _asset("p4", 122, photo)]
    (tmp_path / "source-snapshot.private.json").write_text(
        json.dumps({"owner_excluded_asset_ids": ["excluded"]})
    )
    config = Config()
    config.cache.directory = str(tmp_path / "cache")
    params = SimpleNamespace(
        clips=[SimpleNamespace(asset=asset) for asset in assets],
        client=library,
        original_audio=True,
        recorded_music=True,
        config=config,
        editorial_attempt_dir=tmp_path,
        clip_segments={"shown": (2.0, 7.0)},
        editorial_selections=(),
    )
    planned = {asset.id: (5.0 * at, 5.0) for at, asset in enumerate(assets)}
    return params, planned, tmp_path


def _played(music, planned, seconds=25.0):
    return [(p.recording, round(p.source, 1), p.seconds) for p in music.pieces(planned, seconds)]


def test_photos_of_another_performance_play_on_a_video_the_film_does_not_show(film):
    params, planned, folder = film

    music = recorded_music(params, planned, 25.0, folder)

    assert music is not None
    assert _played(music, planned) == [
        ("unseen", 24.7, 5.0),
        ("shown", 2.0, 10.0),
        ("unseen", 14.4, 10.0),
    ]


@pytest.mark.parametrize("video", ["without sound", "gone"])
def test_a_video_nobody_can_listen_to_plays_on_the_others_like_a_photo(film, video):
    params, planned, folder = film
    silent = folder / "silent.mp4"
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=32x32:d=1", str(silent)]
    subprocess.run(command, check=True)
    params.client.broken["shown"] = silent if video == "without sound" else "gone"

    music = recorded_music(params, planned, 25.0, folder)

    assert music is not None
    assert {name for name, _, _ in _played(music, planned)} == {"unseen"}


def test_an_edited_video_and_one_the_owner_excluded_are_never_heard(film):
    params, planned, folder = film

    recorded_music(params, planned, 25.0, folder)

    assert params.client.fetched == ["shown", "unseen"]


def _performance(config, *names):
    from immich_memories.cache.embedding_cache import HeadFactStore
    from immich_memories.db import open_store
    from immich_memories.triage.activity import ACTIVITY_HEAD
    from immich_memories.triage.heads import HeadFact

    version = config.editorial.active_head_versions[ACTIVITY_HEAD]
    fact = HeadFact(ACTIVITY_HEAD, "performing", 0.9, version)
    HeadFactStore(open_store(config)).remember_facts(
        {name: [fact] for name in names}, encoder_key="test"
    )


def test_auto_plays_a_performance_that_fills_most_of_the_screen_time(film):
    params, planned, folder = film
    params.recorded_music = None
    _performance(params.config, "shown", "p2")
    planned.update(shown=(5.0, 7.0), p2=(12.0, 7.0), p3=(19.0, 1.0))

    music = recorded_music(params, planned, 25.0, folder)

    assert music is not None
    assert ("shown", 2.0, 14.0) in _played(music, planned)


@pytest.mark.parametrize(("heard_until", "plays"), [(9.0, False), (9.5, True)])
def test_auto_needs_music_in_three_quarters_of_what_will_play(
    film, monkeypatch, heard_until, plays
):
    params, _, folder = film
    params.recorded_music = None
    _performance(params.config, "shown")
    # The clip starts at 2 s. Music before the cut and on other videos doesn't count.
    monkeypatch.setitem(_LENGTHS, "shown", heard_until)

    music = recorded_music(params, {"shown": (0.0, 10.0)}, 10.0, folder)

    assert (music is not None) == plays


def test_auto_counts_a_shared_slot_once_and_stops_at_the_next_cut(film):
    params, planned, folder = film
    params.recorded_music = None
    _performance(params.config, "p1", "p2", "shown")
    # Two pictures share 5 s. The video fades into the next photo after 7.5 s.
    planned.update(p2=(0.0, 5.0), shown=(5.0, 8.0), p3=(12.5, 7.5))

    assert recorded_music(params, planned, 25.0, folder) is None
    assert params.client.fetched == []


@pytest.mark.parametrize(("asked", "configured"), [(False, "auto"), (None, "song")])
def test_one_song_wins_even_for_a_performance(film, asked, configured):
    params, planned, folder = film
    params.recorded_music = asked
    params.config.audio.soundtrack = configured
    _performance(params.config, *planned)

    assert recorded_music(params, planned, 25.0, folder) is None
    assert params.client.fetched == []


def test_auto_never_reopens_a_store_to_check_for_a_performance(film):
    from immich_memories.db import close_stores, opened_store

    params, planned, folder = film
    params.recorded_music = None
    _performance(params.config, *planned)
    close_stores()

    assert recorded_music(params, planned, 25.0, folder) is None
    assert opened_store(params.config) is None
    assert params.client.fetched == []


def test_auto_without_performance_evidence_gets_a_song_and_downloads_nothing(film):
    params, planned, folder = film
    params.recorded_music = None

    assert recorded_music(params, planned, 25.0, folder) is None
    assert params.client.fetched == []


def test_the_choice_for_one_film_goes_before_the_setting(film):
    params, planned, folder = film
    params.config.audio.soundtrack, params.recorded_music = "recordings", False
    assert recorded_music(params, planned, 25.0, folder) is None

    params.config.audio.soundtrack, params.recorded_music = "song", True
    assert recorded_music(params, planned, 25.0, folder) is not None


def test_the_setting_decides_for_a_film_nobody_chose_for(film):
    params, planned, folder = film
    params.recorded_music = None
    params.config.audio.soundtrack = "song"
    assert recorded_music(params, planned, 25.0, folder) is None

    params.config.audio.soundtrack = "recordings"
    assert recorded_music(params, planned, 25.0, folder) is not None


def test_a_film_without_its_clips_sound_gets_a_song(film):
    params, planned, folder = film
    params.original_audio = False

    assert recorded_music(params, planned, 25.0, folder) is None


@pytest.mark.parametrize("asked", [None, True])
def test_too_little_music_leaves_the_film_to_a_song(film, asked):
    params, planned, folder = film
    params.recorded_music = asked
    _performance(params.config, *planned)
    params.client.videos = params.client.videos[:1]
    long = {name: (start * 6, held * 6) for name, (start, held) in planned.items()}

    assert recorded_music(params, long, 150.0, folder) is None
    assert params.client.fetched == ["shown"]


def test_cuts_count_from_the_beat_where_each_recording_starts(monkeypatch, tmp_path):
    grids = {"a": tuple(n * 0.5 for n in range(60)), "b": tuple(0.2 + n * 0.6 for n in range(60))}
    monkeypatch.setattr(
        "immich_memories.audio.beat_grid.music_beats",
        lambda path: (grids[path.name], 0.5 if path.name == "a" else 0.6),
    )
    music = RecordedMusic(
        {"a": 0.0, "b": 60.0},
        {"a": 0.0, "b": 0.0},
        [Recording("a", 0, ((0, 30),)), Recording("b", 60, ((0, 30),))],
        {"a": tmp_path / "a", "b": tmp_path / "b"},
    )

    beats, period = recorded_beats(music, {"a": (0.0, 5.2), "b": (5.2, 5.0)}, 10.2)

    # The cut at 5.2 goes on the first recording's beat at 5.0, and the second counts from there.
    assert 5.0 in beats
    assert 5.5 not in beats
    assert min(abs(beat - 5.2) for beat in beats) < 1e-6
    assert min(abs(beat - 5.8) for beat in beats) < 1e-6
    assert period == pytest.approx(0.55)
