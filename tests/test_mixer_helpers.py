"""Tests for audio mixer helpers — pure logic, no FFmpeg."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from immich_memories.audio import mixer_helpers
from immich_memories.audio.mixer import (
    DuckingConfig,
    MixConfig,
    _build_ducking_filter,
    db_to_linear,
)
from immich_memories.audio.mixer_helpers import StemDuckingLevels
from immich_memories.ending_timing import ENDING_SECONDS

# ---------------------------------------------------------------------------
# db_to_linear
# ---------------------------------------------------------------------------


class TestDbToLinear:
    def test_zero_db_is_one(self):
        assert abs(db_to_linear(0.0) - 1.0) < 1e-9

    def test_positive_db_increases(self):
        assert db_to_linear(6.0) > 1.0

    def test_negative_db_clamped_to_min(self):
        # -60dB = 0.001, clamped to min_val=1.0
        assert db_to_linear(-60.0) == 1.0

    def test_large_positive_clamped_to_max(self):
        # 100dB = 100000, clamped to 64
        assert db_to_linear(100.0) == 64.0

    def test_custom_min_max(self):
        result = db_to_linear(0.0, min_val=0.5, max_val=2.0)
        assert abs(result - 1.0) < 1e-9

    def test_20db_is_10(self):
        # 10^(20/20) = 10
        result = db_to_linear(20.0)
        assert abs(result - 10.0) < 1e-6


# ---------------------------------------------------------------------------
# DuckingConfig defaults
# ---------------------------------------------------------------------------


class TestDuckingConfig:
    def test_defaults(self):
        config = DuckingConfig()
        assert config.threshold == 0.02
        assert config.ratio == 4.0
        assert config.attack_ms == 100.0
        assert config.release_ms == 2500.0
        assert config.makeup_db == 0.0
        assert config.music_volume_db == -6.0

    def test_custom_values(self):
        config = DuckingConfig(threshold=0.05, ratio=8.0)
        assert config.threshold == 0.05
        assert config.ratio == 8.0


# ---------------------------------------------------------------------------
# MixConfig defaults
# ---------------------------------------------------------------------------


class TestMixConfig:
    def test_defaults(self):
        config = MixConfig(ducking=DuckingConfig())
        assert config.fade_in_seconds == 2.0
        assert config.fade_out_seconds == ENDING_SECONDS
        assert config.music_starts_at == 0.0
        assert config.normalize_audio is True


# ---------------------------------------------------------------------------
# _build_ducking_filter — pure string building
# ---------------------------------------------------------------------------


class TestBuildDuckingFilter:
    def test_contains_music_volume(self):
        ducking = DuckingConfig(music_volume_db=-8.0)
        config = MixConfig(ducking=ducking)
        parts = _build_ducking_filter(config, ducking, 60.0, Path("music.mp3"))
        joined = ";".join(parts)
        assert "volume=-8.0dB" in joined

    def test_contains_sidechain_params(self):
        ducking = DuckingConfig(threshold=0.03, ratio=6.0)
        config = MixConfig(ducking=ducking)
        parts = _build_ducking_filter(config, ducking, 30.0, Path("music.mp3"))
        joined = ";".join(parts)
        assert "threshold=0.03" in joined
        assert "ratio=6.0" in joined

    def test_fade_in_present(self):
        ducking = DuckingConfig()
        config = MixConfig(ducking=ducking, fade_in_seconds=3.0)
        parts = _build_ducking_filter(config, ducking, 60.0, Path("music.mp3"))
        joined = ";".join(parts)
        assert "afade=t=in" in joined

    def test_fade_out_present(self):
        ducking = DuckingConfig()
        config = MixConfig(ducking=ducking, fade_out_seconds=5.0)
        parts = _build_ducking_filter(config, ducking, 60.0, Path("music.mp3"))
        joined = ";".join(parts)
        assert "afade=t=out" in joined
        assert "st=55.0" in joined  # 60 - 5 = 55

    def test_no_fade_when_zero(self):
        ducking = DuckingConfig()
        config = MixConfig(ducking=ducking, fade_in_seconds=0, fade_out_seconds=0)
        parts = _build_ducking_filter(config, ducking, 30.0, Path("music.mp3"))
        joined = ";".join(parts)
        assert "afade" not in joined

    def test_normalize_audio_uses_loudnorm(self):
        ducking = DuckingConfig()
        config = MixConfig(ducking=ducking, normalize_audio=True)
        parts = _build_ducking_filter(config, ducking, 30.0, Path("music.mp3"))
        joined = ";".join(parts)
        assert "loudnorm" in joined

    def test_no_normalize_uses_asplit(self):
        """Without loudnorm, audio still needs asplit for sidechaincompress + amix."""
        ducking = DuckingConfig()
        config = MixConfig(ducking=ducking, normalize_audio=False)
        parts = _build_ducking_filter(config, ducking, 30.0, Path("music.mp3"))
        joined = ";".join(parts)
        assert "asplit=2" in joined
        assert "loudnorm" not in joined

    def test_ends_in_the_limited_mix_without_a_label(self):
        ducking = DuckingConfig()
        config = MixConfig(ducking=ducking)
        parts = _build_ducking_filter(config, ducking, 30.0, Path("music.mp3"))
        joined = ";".join(parts)
        # The encoder adds the label, after a loud moment it may have to turn down.
        assert joined.endswith("atrim=0:30.0")


# ---------------------------------------------------------------------------
# StemDuckingLevels defaults
# ---------------------------------------------------------------------------


class TestStemDuckingLevels:
    def test_defaults(self):
        levels = StemDuckingLevels()
        assert levels.drums_db == -3.0
        assert levels.bass_db == -6.0
        assert levels.vocals_db == -12.0
        assert levels.other_db == -9.0

    def test_custom_levels(self):
        levels = StemDuckingLevels(drums_db=-1.0, vocals_db=-20.0)
        assert levels.drums_db == -1.0
        assert levels.vocals_db == -20.0


# ---------------------------------------------------------------------------
# Music read inside the graph (#3114)
# ---------------------------------------------------------------------------


class TestMusicIsReadInsideTheGraph:
    """FFmpeg 7 reads each `-i` file on its own thread. Fed that way, the music
    under the image's FFmpeg 7.1 stopped partway in 11 of 20 identical mixes and
    left the film's end without it; read by the graph, 20 of 20 came out whole."""

    def test_music_ducking(self, monkeypatch, tmp_path):
        from immich_memories.audio import mixer

        music = tmp_path / "music.wav"
        # WHY: ffprobe is the duration boundary; the track already covers the film
        monkeypatch.setattr(mixer, "get_audio_duration", lambda _path: 60.0)
        cmd, graph = _mix_command(
            monkeypatch, tmp_path, mixer, mixer.mix_audio_with_ducking, [music]
        )
        assert cmd.count("-i") == 1
        assert f"amovie={music}," in graph

    def test_stem_ducking(self, monkeypatch, tmp_path):
        stems = [tmp_path / "vocals.wav", tmp_path / "accompaniment.wav"]
        cmd, graph = _mix_command(
            monkeypatch, tmp_path, mixer_helpers, mixer_helpers.mix_audio_with_stem_ducking, stems
        )
        assert cmd.count("-i") == 1
        assert all(f"amovie={stem}," in graph for stem in stems)

    def test_four_stem_ducking(self, monkeypatch, tmp_path):
        stems = [tmp_path / f"{name}.wav" for name in ("drums", "bass", "vocals", "other")]
        cmd, graph = _mix_command(
            monkeypatch, tmp_path, mixer_helpers, mixer_helpers.mix_audio_with_4stem_ducking, stems
        )
        assert cmd.count("-i") == 1
        assert all(f"amovie={stem}," in graph for stem in stems)


def _mix_command(monkeypatch, tmp_path, module, mix, inputs) -> tuple[list[str], str]:
    commands: list[list[str]] = []
    # WHY: ffprobe is the duration boundary; the film's length is all the graph needs
    monkeypatch.setattr(module, "get_video_duration", lambda _path: 30.0)
    # WHY: the stems' own ffprobe; they already cover the film
    monkeypatch.setattr(mixer_helpers, "stems_covering", lambda paths, _duration: paths)

    def run(cmd, **_):
        commands.append(cmd)
        return SimpleNamespace(stdout="")

    # WHY: subprocess.run is the FFmpeg process boundary; carry_capture_instant reads its output
    monkeypatch.setattr(module.subprocess, "run", run)
    monkeypatch.setattr(module, "carry_capture_instant", lambda *_: None)
    mix(tmp_path / "film.mp4", *inputs, tmp_path / "out.mp4")
    # The film is mixed once, then listened to.
    cmd, _listen = commands
    return cmd, cmd[cmd.index("-filter_complex") + 1]
