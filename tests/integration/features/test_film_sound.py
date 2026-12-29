"""The film's sound: your own track, its volume, the clips' own sound and the bundled tracks.

Each test listens to the finished film (loudness at the track's and the clip's own pitch).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories.audio.generators.flash_service import FlashService, Take
from immich_memories.audio.recorded_mix import heard_from
from immich_memories.audio.song_loop import decode_stereo, write_wav
from immich_memories.speech.fireredvad import FireRedSpeechDetector
from tests.e2e import fake_immich as fake_immich_module
from tests.e2e.fake_immich import FakeImmichServer
from tests.e2e.fake_library import CARRIERS
from tests.features.cli_harness import OutboundTrap, UserHome, basic_config, film_facts
from tests.flash_service_fakes import StubWorker, serving
from tests.integration.features import real_editor
from tests.integration.features.cuts import story_of
from tests.integration.features.film_probe import film_loudness, loudness
from tests.integration.features.immich_server import LibraryServer
from tests.integration.features.library import (
    QUIET_DAY,
    RenderedRun,
    one_day,
    render,
    render_into,
    the_day_only,
)
from tests.speech_videos import SPEECH_FIXTURES, SUNG
from tests.test_score_shape import _score

# A day of one clip with its own sound recorded (a phone's recording) and no stills.
HUM_DAY = the_day_only(lambda p: p.is_video and p.voiced)
# The clip's sound is a real recording (water, wind): measured in the band a hum would sit in.
HUM_HZ = 220
TRACK_HZ = 660
_TITLE = 3.0


@pytest.fixture(scope="module")
def own_track(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A music file of your own: a steady 660 Hz note, long enough for any film here."""
    track = tmp_path_factory.mktemp("music") / "track.wav"
    subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={TRACK_HZ}:duration=60",
            "-ac",
            "2",
            "-y",
            str(track),
        ],
        check=True,
    )
    return track


@pytest.fixture
def bundled_tracks() -> None:
    """The bundled tracks the `music` extra installs; `make dev-test-features` adds it.

    Without them a run rightly adds no music and says so, and the tests below would read that
    as a broken fallback rather than a missing install.
    """
    from immich_memories.audio.bundled_music import bundled_library

    assert bundled_library() is not None, "the music extra is missing: make dev-test-features"


@pytest.mark.feature("generate.duration")
@pytest.mark.feature("music.bundled-default")
@pytest.mark.usefixtures("bundled_tracks")
def test_a_thin_day_finishes_short_of_its_duration_with_a_bundled_track(
    library_home: UserHome, tmp_path
):
    """No --music and no generator configured: automatic music is a bundled track."""
    run = render_into(library_home, tmp_path, *one_day(QUIET_DAY, "--duration", "60"))
    facts = film_facts(run.film)

    assert facts.duration < 30
    mean, _ = loudness(run.film)
    assert mean > -40, mean
    assert "Optional music failed" not in run.result.output


@pytest.fixture(scope="module")
def hum_with_track(library_home: UserHome, own_track: Path, tmp_path_factory) -> RenderedRun:
    directory = tmp_path_factory.mktemp("hum-loud")
    return render_into(
        library_home,
        directory,
        *one_day(HUM_DAY, "--music", str(own_track), "--music-volume", "0.8"),
    )


def _clip_window(home: UserHome, run: RenderedRun) -> tuple[float, float]:
    shot = story_of(home, run.run_id)[0]
    return shot.at + 0.5, shot.at + shot.seconds - 0.5


@pytest.mark.feature("music.own-track")
def test_your_own_track_plays_and_drops_under_the_clips_own_sound(
    library_home: UserHome, hum_with_track: RenderedRun
):
    film = hum_with_track.film
    start, end = _clip_window(library_home, hum_with_track)

    over_title, _ = loudness(film, 0.5, _TITLE - 0.5, tone=TRACK_HZ)
    over_clip, _ = loudness(film, start, end, tone=TRACK_HZ)
    hum, _ = loudness(film, start, end, tone=HUM_HZ)

    assert over_title > -45, over_title
    # The clip's own recording stays audible, and the track ducks while it plays.
    assert hum > -45, hum
    assert over_clip < over_title - 3, (over_clip, over_title)


_BEAT = 60 / 117.2


def _click_song(path: Path, seconds: float) -> Path:
    """A song of your own with nothing in it but its beat, a click every ``_BEAT`` seconds."""
    rng = np.random.default_rng(3)
    mono = 0.02 * rng.standard_normal(int(seconds * 48_000)).astype(np.float32)
    for click in np.arange(0.137, seconds - 0.1, _BEAT):
        at = round(click * 48_000)
        mono[at : at + 480] += np.hanning(480) * np.sign(rng.standard_normal(480))
    write_wav(np.repeat(mono[:, None], 2, axis=1), path)
    return path


@pytest.mark.feature("music.own-track")
def test_your_own_song_shorter_than_the_film_plays_on_in_step(library_home: UserHome, tmp_path):
    """Heard in the finished film: the clicks after the song's end stay on its beat."""
    song = _click_song(tmp_path / "song.wav", 11.3)

    run = render_into(
        library_home, tmp_path / "film", "generate", "--start", "2025-07-12", "--end",
        "2025-07-16", "--include-photos", "--quiet", "--no-original-audio", "--music", str(song),
    )  # fmt: skip

    length = film_facts(run.film).duration
    assert length > 23, "the film has to outlast the song twice"
    sound = decode_stereo(run.film).mean(axis=1)
    # What is left of each 10 ms after the song's end and before the film's closing fade.
    heard = np.abs(sound[: sound.size // 480 * 480]).reshape(-1, 480).max(axis=1)
    after = heard[1200 : int((length - 4) * 100)]
    clicks = 12 + np.flatnonzero(after > 0.5 * after.max()) / 100
    assert np.unique(np.round(clicks / _BEAT)).size > 0.9 * (length - 16) / _BEAT
    # One phase for all of them, whatever the film's own start adds.
    turns = np.exp(2j * np.pi * clicks / _BEAT)
    apart = np.angle(turns * np.conj(turns.mean())) / (2 * np.pi) * _BEAT
    assert np.abs(apart).max() < 0.05, apart
    # And it is the phase the song opened with.
    first = np.flatnonzero(heard[:300] > 0.5 * heard[:300].max()) / 100
    shift = np.angle(np.exp(2j * np.pi * first / _BEAT).mean() * np.conj(turns.mean()))
    assert abs(shift) / (2 * np.pi) * _BEAT < 0.03


@pytest.mark.feature("music.own-track")
def test_music_volume_sets_how_loud_your_track_plays(
    library_home: UserHome, own_track: Path, hum_with_track: RenderedRun, tmp_path
):
    quiet = render_into(
        library_home,
        tmp_path,
        *one_day(HUM_DAY, "--music", str(own_track), "--music-volume", "0.2"),
    )

    loud_level, _ = loudness(hum_with_track.film, 0.5, _TITLE - 0.5, tone=TRACK_HZ)
    quiet_level, _ = loudness(quiet.film, 0.5, _TITLE - 0.5, tone=TRACK_HZ)
    assert loud_level - quiet_level > 6, (loud_level, quiet_level)


@pytest.mark.feature("audio.film-loudness")
@pytest.mark.feature("audio.original-audio-off")
def test_no_original_audio_and_no_music_make_a_silent_film(
    library_home: UserHome, hum_with_track: RenderedRun, tmp_path
):
    silent = render_into(
        library_home, tmp_path, *one_day(HUM_DAY, "--no-music", "--no-original-audio")
    )
    start, end = _clip_window(library_home, silent)

    _, peak = loudness(silent.film)
    # The same clip keeps its hum when its own sound is on.
    kept, _ = loudness(
        hum_with_track.film, *_clip_window(library_home, hum_with_track), tone=HUM_HZ
    )
    assert peak < -80, peak
    assert loudness(silent.film, start, end, tone=HUM_HZ)[0] < kept - 30
    assert film_facts(silent.film).duration == pytest.approx(
        film_facts(hum_with_track.film).duration, abs=0.1
    )


@pytest.mark.feature("audio.film-loudness")
def test_a_film_without_music_is_as_loud_as_one_with_a_song(
    library_home: UserHome, hum_with_track: RenderedRun, tmp_path
):
    alone = render_into(library_home, tmp_path, *one_day(HUM_DAY, "--no-music"))

    assert film_facts(alone.film).duration == pytest.approx(
        film_facts(hum_with_track.film).duration, abs=0.1
    )
    assert film_loudness(alone.film) == pytest.approx(-14, abs=0.6)
    assert film_loudness(hum_with_track.film) == pytest.approx(-14, abs=0.6)


@pytest.mark.feature("music.bundled-default")
@pytest.mark.usefixtures("bundled_tracks")
def test_a_failed_music_generator_falls_back_to_a_bundled_track_with_a_warning(
    immich: LibraryServer, tmp_path
):
    home = UserHome(tmp_path / "home")
    config = basic_config(immich.base_url, immich.api_key, home)
    # Nothing answers on this port, so every generation attempt fails.
    config["advanced"]["musicgen"] = {"enabled": True, "base_url": "http://127.0.0.1:9"}
    home.write_config(config)

    run = render(home, *one_day(QUIET_DAY))

    assert "Optional music failed" in run.result.output
    assert "used a bundled track instead" in run.result.output
    mean, _ = loudness(run.film)
    assert mean > -40, mean


class _Flash(StubWorker):
    """A Flash that writes its score faster than any genre and plays a steady note."""

    def __init__(self, song: Path):
        super().__init__()
        self.song, self.abc = song, _score().replace("Q:1/4=120", "Q:1/4=200")

    def __call__(self, take: Take, output: Path) -> dict:
        answer = super().__call__(take, output)
        if not take.score_only:
            shutil.copy(self.song, output)
        return answer


@pytest.mark.feature("music.generated")
def test_a_score_outside_the_genres_tempo_still_gives_the_film_its_shaped_song(
    immich: LibraryServer, own_track: Path, tmp_path
):
    """Quiet single pictures, then a day of three: the film has a biggest moment."""
    flash = _Flash(own_track)
    service = FlashService(flash, ready=lambda: True, workdir=tmp_path / "service")
    home = UserHome(tmp_path / "home")
    config = basic_config(immich.base_url, immich.api_key, home)
    with serving(service) as url:
        config["advanced"]["ace_step"] = {"enabled": True, "flash_api_url": url}
        home.write_config(config)
        run = render(
            home, "generate", "--start", "2025-07-15", "--end", "2025-07-29", "--include-photos"
        )

    (shape,) = home.root.rglob("flash_v0.shape.json")
    assert json.loads(shape.read_text())["reason"] == ""
    song = flash.seen[-1]
    assert song.score and song.bpm == 200
    mean, _ = loudness(run.film, tone=TRACK_HZ)
    assert mean > -45, mean


def _sung(clip: Path, target: Path, times: int = 1) -> Path:
    """The clip's own picture, played ``times`` over, with singing for its sound.

    Nothing is sung at the track's pitch. It has a keyframe every second, like a phone's recording:
    the app samples those, and with only the copies' first frames the clip would read as frozen.
    """
    audio = np.load(SPEECH_FIXTURES / SUNG).astype(np.float32) / 32768.0
    subprocess.run(  # noqa: S603 -- fixed ffmpeg argv
        [
            *("ffmpeg", "-v", "error", "-y", "-stream_loop", str(times - 1), "-i", str(clip)),
            *("-f", "f32le", "-ar", "16000", "-ac", "1", "-i", "pipe:0"),
            *("-af", f"bandreject=f={TRACK_HZ}:width_type=h:w=400"),
            *("-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-shortest"),
            *("-c:v", "libx264", "-preset", "ultrafast", "-g", "25"),
            str(target),
        ],
        input=np.tile(audio, 40).tobytes(),
        check=True,
    )
    return target


@pytest.mark.feature("music.own-track")
@pytest.mark.fake_immich_only("the clip's file and its camera data are changed for the test")
@pytest.mark.parametrize("edited", [False, True], ids=["concert", "edited-export"])
def test_the_track_steps_aside_for_a_concert_and_plays_on_over_an_edited_export(
    edited: bool,
    fake_immich: FakeImmichServer,
    outbound_trap: OutboundTrap,
    own_track: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    if not FireRedSpeechDetector().available:
        pytest.skip("onnxruntime or kaldi-native-fbank not installed (the editorial extra)")
    clip = next(p for p in CARRIERS if p.day == HUM_DAY)
    if edited:
        # What an app's export looks like in Immich: no camera, and a name no camera writes.
        assets = tuple(
            asset
            | {"originalFileName": "Our summer.mp4"}
            | {"exifInfo": asset["exifInfo"] | {"make": None, "model": None}}
            if asset["id"] == clip.asset_id
            else asset
            for asset in fake_immich_module.TIMELINE_ASSETS
        )
        monkeypatch.setattr(fake_immich_module, "TIMELINE_ASSETS", assets)
    # The real editor: it listens to the clip, which the scripted one the other tests use doesn't.
    home = real_editor.home_on(tmp_path / "home", fake_immich, outbound_trap.env())
    sung = _sung(fake_immich.original(clip.asset_id), tmp_path / "sung.mp4")

    with fake_immich.serving({clip.asset_id: sung}):
        # Only this clip: with photos to show, the editor leaves an edited export out.
        day = ("--start", HUM_DAY, "--end", HUM_DAY, "--no-photos", "--quiet")
        day += ("--accept-any-provenance",)
        run = real_editor.generate(home, *day, "--music", str(own_track))
    assert [row["asset_id"] for row in run.carriers] == [clip.asset_id]
    (shot,) = run.shots
    start, end = shot.started, shot.at + shot.seconds - 0.5
    # The end of the fade-in, over the title: a little under the track's own level.
    over_title, _ = loudness(run.film, 1.2, 1.9, tone=TRACK_HZ)
    over_clip, _ = loudness(run.film, start, end, tone=TRACK_HZ)
    singing, _ = loudness(run.film, start, end, tone=HUM_HZ)

    if edited:
        assert over_clip > over_title, (over_clip, over_title)
        assert singing < -60, singing
    else:
        assert over_clip < over_title - 10, (over_clip, over_title)
        assert singing > -45, singing


@pytest.mark.feature("music.recordings")
@pytest.mark.fake_immich_only("the clip's file is changed for the test")
@pytest.mark.parametrize("times", [4, 1], ids=["enough", "too-little"])
def test_a_film_can_play_on_the_music_recorded_in_its_video(
    times: int, fake_immich: FakeImmichServer, outbound_trap: OutboundTrap, tmp_path: Path
):
    """The title plays the recording too, or a song where five seconds of it can't carry the film.

    Either way each second of the clip is heard under its own picture.
    """
    if not FireRedSpeechDetector().available:
        pytest.skip("onnxruntime or kaldi-native-fbank not installed (the editorial extra)")
    clip = next(p for p in CARRIERS if p.day == HUM_DAY)
    home = real_editor.home_on(tmp_path / "home", fake_immich, outbound_trap.env())
    sung = _sung(fake_immich.original(clip.asset_id), tmp_path / "sung.mp4", times)

    with fake_immich.serving({clip.asset_id: sung}):
        day = ("--start", HUM_DAY, "--end", HUM_DAY, "--no-photos", "--quiet")
        plain = real_editor.generate(home, *day, "--no-music")
        run = real_editor.generate(home, *day, "--music", "recordings")

    _plays_in_step(sung, plain, run, all_through=times > 1)


def _plays_in_step(
    sung: Path, plain: real_editor.EditedFilm, run: real_editor.EditedFilm, *, all_through: bool
) -> None:
    """The clip is heard under its own picture; the title has music, the clip's own or a song."""
    (shot,) = run.shots
    held = shot.seconds - 1.0
    in_step = heard_from(sung, plain.film, shot.started, held)
    under_clip = heard_from(sung, run.film, shot.started, held)
    assert in_step is not None and under_clip is not None, (in_step, under_clip)
    # The fixture sings the same few seconds over and over.
    again = np.load(SPEECH_FIXTURES / SUNG).size / 16000
    apart = (under_clip - in_step) % again
    assert min(apart, again - apart) < 0.05, (in_step, under_clip)
    # The shot starts somewhere in the second from `shot.at` on: before that, only the title.
    (title, _), (silent, _) = (loudness(made.film, 0.3, shot.at) for made in (run, plain))
    assert title > silent + 20
    assert film_loudness(run.film) == pytest.approx(-14, abs=0.6)
    assert (heard_from(sung, run.film, 0.0, shot.at + 0.3) is not None) == all_through
