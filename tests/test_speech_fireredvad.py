"""Tests for the FireRedVAD-backed `SpeechDetector`.

`TestFireRedSpeechDetector` runs the real vendored ONNX model over
`tests/fixtures/speech/synthetic_speech_16k.npy` -- no mocks, skipped when
onnxruntime/kaldi-native-fbank aren't installed. The fixture is synthesised by
`tests/fixtures/speech/generate_synthetic_speech.py`; it contains no recording
of anyone. `TestFireRedSpeechDetectorMocked` mocks the onnxruntime/
kaldi_native_fbank import boundary (same idiom as the `panns_inference`
unavailable test in tests/test_audio.py) to exercise the load/detect paths
without the real packages.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from immich_memories.speech.fireredvad import (
    FireRedSpeechDetector,
    _extract_features,
    regions_from_probs,
)
from immich_memories.speech.models import SpeechRegion
from tests.module_stubs import swapped_modules

FIXTURE = Path(__file__).parent / "fixtures" / "speech" / "synthetic_speech_16k.npy"
SINGING_FIXTURE = Path(__file__).parent / "fixtures" / "speech" / "singing_excerpt_16k.npy"

# The fixture is two ~1.2 s runs of syllables around a 0.5 s pause; see the
# generator for the exact layout.
PAUSE_START = 1.30
PAUSE_END = 1.70


def _fixture_audio() -> np.ndarray:
    """The fixture as the [-1, 1] float32 the detector's callers pass in."""
    return np.load(FIXTURE).astype(np.float32) / 32768.0


def _singing_audio() -> np.ndarray:
    """A real CC0 sung excerpt (see CREDITS.md), as the [-1, 1] float32 callers pass in."""
    return np.load(SINGING_FIXTURE).astype(np.float32) / 32768.0


class TestFireRedSpeechDetector:
    """Real model, real feature pipeline -- the only tests that catch scale/CMVN drift."""

    @pytest.fixture(autouse=True)
    def _require_model(self):
        if not FireRedSpeechDetector().available:
            pytest.skip("onnxruntime or kaldi-native-fbank not installed")

    def test_detects_speech_and_keeps_the_pause(self):
        regions = FireRedSpeechDetector().detect(_fixture_audio(), 16000)

        covered = sum(region.duration for region in regions)
        assert covered > 2.0  # of a 3.0 s fixture
        assert not any(region.start < PAUSE_END and region.end > PAUSE_START for region in regions)

    def test_feature_pipeline_matches_the_vendored_models_normalisation(self):
        # These two numbers are the whole point of the fixture. `_INT16_SCALE`
        # and the inlined CMVN tables define an affine map from raw fbank to
        # model input; dropping the int16 scale or regenerating the tables from
        # a different cmvn.ark moves the mean by whole units. Silence alone
        # cannot catch that -- it comes back empty either way.
        features = _extract_features(_fixture_audio(), 16000)

        assert features.shape == (298, 80)
        assert float(features.mean()) == pytest.approx(-2.258, abs=0.02)
        assert float(features.std()) == pytest.approx(3.128, abs=0.02)

    def test_silence_yields_no_regions(self):
        assert FireRedSpeechDetector().detect(np.zeros(16000 * 3, dtype=np.float32), 16000) == []

    def test_real_singing_scores_a_higher_music_fraction_than_modelled_speech(self):
        # WHY real audio, not another synthesis: the AED head was trained on real
        # recordings, and only real sung audio proves it actually separates singing
        # from this fixture's modelled speech, rather than both reading as neither.
        _, singing_fraction = FireRedSpeechDetector().detect_with_music(_singing_audio(), 16000)
        _, speech_fraction = FireRedSpeechDetector().detect_with_music(_fixture_audio(), 16000)

        assert singing_fraction > 0.5
        assert speech_fraction < 0.2
        assert singing_fraction > speech_fraction


def _heard(monkeypatch, scores, **settings):
    detector = FireRedSpeechDetector(**settings)
    # WHY: supply overlapping scores at the model boundary without needing recorded audio.
    monkeypatch.setattr(detector, "_probs", lambda _audio, _rate: np.array(scores))
    audio = np.zeros(160 * len(scores), dtype=np.float32)
    regions, fraction = detector.detect_with_music(audio, 16000)
    assert detector.detect(audio, 16000) == regions
    return regions, fraction


class TestFireRedSpeechDetectorContract:
    """Guards that hold with or without the optional packages installed."""

    def test_unavailable_detector_returns_empty(self):
        detector = FireRedSpeechDetector()
        detector._available = False

        assert detector.detect(np.zeros(16000, dtype=np.float32), 16000) == []

    def test_a_song_with_words_is_not_an_utterance(self, monkeypatch):
        assert _heard(monkeypatch, [[0.6, 0.8, 0.7]] * 200) == ([], 1.0)

    def test_talk_either_side_of_music_survives_even_with_a_long_pause_setting(self, monkeypatch):
        talk, music, voice_over_music = [0.8, 0.0, 0.0], [0.5, 0.1, 0.7], [0.9, 0.1, 0.8]
        heard = [talk] * 100 + [music] * 100 + [voice_over_music] * 100

        regions, fraction = _heard(monkeypatch, heard, min_silence_ms=2000)

        assert regions == [SpeechRegion(0.0, 1.0), SpeechRegion(2.0, 3.0)]
        assert fraction == pytest.approx(1 / 3)

    def test_a_short_sung_sound_does_not_break_a_sentence(self, monkeypatch):
        talk, note = [0.8, 0.0, 0.0], [0.4, 0.8, 0.0]
        heard = [talk] * 100 + [note] * 75 + [talk] * 100
        assert _heard(monkeypatch, heard) == ([SpeechRegion(0.0, 2.75)], 0.0)

    def test_wrong_sample_rate_is_rejected(self):
        with pytest.raises(ValueError, match="16000 Hz"):
            FireRedSpeechDetector().detect(np.zeros(48000, dtype=np.float32), 48000)


class TestRegionsFromProbs:
    """Pure hysteresis logic -- no ONNX/fbank boundary involved."""

    def test_all_silent_yields_no_regions(self):
        probs = np.zeros(50, dtype=np.float32)

        assert regions_from_probs(probs, threshold=0.4, min_silence_ms=200) == []

    def test_short_dip_does_not_split_one_utterance(self):
        # 30 speech frames, a 5-frame dip (< 20 frames = 200ms at 10ms/frame),
        # then 30 more speech frames -- must stay one region, not two.
        probs = np.concatenate([np.full(30, 0.9), np.full(5, 0.1), np.full(30, 0.9)]).astype(
            np.float32
        )

        regions = regions_from_probs(probs, threshold=0.4, min_silence_ms=200)

        assert regions == [SpeechRegion(0.0, 0.65)]

    def test_silence_longer_than_min_closes_the_region(self):
        # 20 speech frames, then 25 silent frames (> 200ms) -- region closes
        # at the last speech frame, not extended into the silence.
        probs = np.concatenate([np.full(20, 0.9), np.zeros(25)]).astype(np.float32)

        regions = regions_from_probs(probs, threshold=0.4, min_silence_ms=200)

        assert regions == [SpeechRegion(0.0, 0.20)]

    def test_trailing_speech_without_eof_silence_still_closes(self):
        probs = np.full(15, 0.9, dtype=np.float32)

        regions = regions_from_probs(probs, threshold=0.4, min_silence_ms=200)

        assert regions == [SpeechRegion(0.0, 0.15)]


class TestFireRedSpeechDetectorMocked:
    """Boundary-mocked load/detect paths (no real onnxruntime/kaldi-native-fbank needed)."""

    def test_load_import_error_reports_unavailable(self):
        detector = FireRedSpeechDetector()

        # WHY: forces `import onnxruntime` to raise ImportError so _load()'s
        # except branch is exercised even when onnxruntime happens to be
        # installed.
        # WHY: stand-ins for the imports alone; see tests/module_stubs.py.
        with swapped_modules({"onnxruntime": None}):
            assert detector.available is False

    def test_load_success_caches_session_and_reports_available(self):
        detector = FireRedSpeechDetector()

        # WHY: mocks the onnxruntime/kaldi_native_fbank import boundary so
        # _load()'s success path is exercised without the real packages.
        fake_knf = SimpleNamespace()
        fake_ort = SimpleNamespace(
            disable_telemetry_events=lambda: None,
            InferenceSession=lambda *_a, **_kw: "fake-session",
        )

        # WHY: stand-ins for the imports alone; see tests/module_stubs.py.
        with swapped_modules({"kaldi_native_fbank": fake_knf, "onnxruntime": fake_ort}):
            assert detector.available is True

        assert detector._session == "fake-session"

    def test_detect_success_builds_regions_from_probs(self):
        detector = FireRedSpeechDetector(threshold=0.4, min_silence_ms=200)
        detector._available = True

        # WHY: mocks the onnxruntime session's `run()` and kaldi_native_fbank's
        # feature extraction so detect()'s probs-to-region conversion is
        # exercised without the real model/audio pipeline.
        probs = np.zeros((1, 40, 3), dtype=np.float32)
        probs[0, 5:35, 0] = 0.9  # 300ms of speech at 10ms/frame

        class _FakeSession:
            def run(self, _output_names, _inputs):
                return [probs]

        detector._session = _FakeSession()

        fake_fbank = SimpleNamespace(
            num_frames_ready=40,
            accept_waveform=lambda *_a, **_kw: None,
            get_frame=lambda _i: [0.0] * 80,
        )
        fake_knf = SimpleNamespace(
            FbankOptions=lambda: SimpleNamespace(
                frame_opts=SimpleNamespace(), mel_opts=SimpleNamespace()
            ),
            OnlineFbank=lambda _opts: fake_fbank,
        )

        # WHY: stand-ins for the imports alone; see tests/module_stubs.py.
        with swapped_modules({"kaldi_native_fbank": fake_knf}):
            regions = detector.detect(np.zeros(16000, dtype=np.float32), 16000)

        assert len(regions) == 1
        assert regions[0].start == pytest.approx(0.05)
        assert regions[0].end == pytest.approx(0.35)

    def test_detect_with_music_reports_the_music_and_singing_share(self):
        detector = FireRedSpeechDetector(threshold=0.4, min_silence_ms=200)
        detector._available = True

        # WHY: mocks the onnxruntime session's `run()` boundary -- 4 seconds split
        # evenly between speech-only and music-only, so the expected fraction (0.5)
        # is exact rather than threshold-sensitive.
        probs = np.zeros((1, 400, 3), dtype=np.float32)
        probs[0, :200, 0] = 0.9  # speech
        probs[0, 200:, 2] = 0.9  # music

        class _FakeSession:
            def run(self, _output_names, _inputs):
                return [probs]

        detector._session = _FakeSession()

        fake_fbank = SimpleNamespace(
            num_frames_ready=400,
            accept_waveform=lambda *_a, **_kw: None,
            get_frame=lambda _i: [0.0] * 80,
        )
        fake_knf = SimpleNamespace(
            FbankOptions=lambda: SimpleNamespace(
                frame_opts=SimpleNamespace(), mel_opts=SimpleNamespace()
            ),
            OnlineFbank=lambda _opts: fake_fbank,
        )

        # WHY: stand-ins for the imports alone; see tests/module_stubs.py.
        with swapped_modules({"kaldi_native_fbank": fake_knf}):
            regions, fraction = detector.detect_with_music(np.zeros(16000, dtype=np.float32), 16000)

        assert len(regions) == 1
        assert fraction == pytest.approx(0.5)

    def test_a_sound_heard_more_as_speech_than_as_music_is_no_music(self, monkeypatch):
        speech_over_a_toy_horn = [0.9, 0.05, 0.6]
        a_song_with_words = [0.6, 0.8, 0.7]

        heard = [speech_over_a_toy_horn] * 200 + [a_song_with_words] * 200
        assert _heard(monkeypatch, heard) == ([SpeechRegion(0.0, 2.0)], 0.5)

    def test_drawn_out_calls_are_no_music_but_a_held_melody_is(self, monkeypatch):
        silence, sung = [0.1, 0.0, 0.0], [0.2, 0.8, 0.0]
        three_calls = ([sung] * 50 + [silence] * 50) * 3
        a_melody_with_breaths = ([sung] * 60 + [silence] * 15) * 4

        assert _heard(monkeypatch, three_calls) == ([], 0.0)
        assert _heard(monkeypatch, a_melody_with_breaths) == ([], pytest.approx(0.95))

    def test_detect_with_music_on_an_unavailable_detector_is_silent(self):
        detector = FireRedSpeechDetector()
        detector._available = False

        regions, fraction = detector.detect_with_music(np.zeros(16000, dtype=np.float32), 16000)

        assert regions == []
        assert fraction == 0.0

    def test_detect_with_music_on_audio_too_short_for_one_frame_is_silent(self):
        detector = FireRedSpeechDetector()
        detector._available = True

        # WHY: mocks kaldi_native_fbank reporting zero ready frames, the real outcome
        # for audio shorter than one 25ms window -- no ONNX session is ever reached.
        fake_fbank = SimpleNamespace(
            num_frames_ready=0,
            accept_waveform=lambda *_a, **_kw: None,
            get_frame=lambda _i: [0.0] * 80,
        )
        fake_knf = SimpleNamespace(
            FbankOptions=lambda: SimpleNamespace(
                frame_opts=SimpleNamespace(), mel_opts=SimpleNamespace()
            ),
            OnlineFbank=lambda _opts: fake_fbank,
        )

        # WHY: stand-ins for the imports alone; see tests/module_stubs.py.
        with swapped_modules({"kaldi_native_fbank": fake_knf}):
            regions, fraction = detector.detect_with_music(np.zeros(160, dtype=np.float32), 16000)

        assert regions == []
        assert fraction == 0.0
