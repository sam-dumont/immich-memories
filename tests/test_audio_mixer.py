"""Unit tests for AudioMixerService strategy selection and mixing logic."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from immich_memories.processing.assembly_config import (
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.audio_mixer_service import AudioMixerService

SERVICE = "immich_memories.processing.audio_mixer_service"


def test_effects_off_leave_the_ffmpeg_music_filter_unchanged():
    from immich_memories.audio.mixer import DuckingConfig, MixConfig, _build_ducking_filter

    config = MixConfig(ducking=DuckingConfig())
    chain = _build_ducking_filter(config, config.ducking, 12, Path("song.wav"))
    assert chain[0] == (
        "amovie=song.wav,atrim=0:12,volume=-6.0dB,afade=t=in:st=0.0:d=2.0,"
        "afade=t=out:st=9.5:d=2.5[music]"
    )


@pytest.mark.parametrize("detected", [True, False])
def test_only_the_sounding_part_of_the_banked_video_lowers_the_music(
    tmp_path, sample_config, detected
):
    import json

    from immich_memories.analysis.clips.bound_sample import source_metadata_digest
    from immich_memories.analysis.clips.clip_facts import facts_producer
    from immich_memories.analysis.runtime.plan import EditorialSelection
    from immich_memories.audio.mixer import music_lift_windows
    from immich_memories.generate import GenerationParams
    from immich_memories.store.cut_measurements import PendingMeasurements
    from tests.annotation_rows import annotation_store
    from tests.conftest import make_clip

    clip = make_clip("cheer", duration=12)
    params = GenerationParams([clip], tmp_path / "film.mp4", sample_config)
    store = annotation_store()
    settings = json.dumps(sample_config.speech.model_dump(), sort_keys=True)
    producer = facts_producer(settings if detected else "no-speech")
    # A saved cut may still know the words, even with no detector on the render machine.
    params.editorial_selections = (EditorialSelection(clip.asset.id, speech=((5.1, 5.2),)),)
    with PendingMeasurements(store) as bank:
        bank.motion_residual(
            asset_id=clip.asset.id,
            source_digest=source_metadata_digest(clip.asset),
            producer=producer,
            measured={
                "loudness": [[i / 2, -15 if i in (0, 6, 8, 9, 10, 14) else -30] for i in range(24)],
                "speech": [[3.1, 3.2]] if detected else [],
            },
        )
    # Seconds 2 to 6 of the source play from 10 s in the film. The burst at 4 s is heard.
    parts = [{"key": clip.asset.id, "sound": (2.0, 10.0, 4.0)}]
    assert not music_lift_windows(params, parts, store)
    sample_config.effects.level = "light"
    wanted = [(12.0, 13.0)] if detected else [(11.0, 11.5), (12.0, 13.0)]
    assert music_lift_windows(params, parts, store) == wanted
    params.original_audio = False
    assert not music_lift_windows(params, parts, store)


def test_a_title_trim_and_a_crossfade_both_move_the_loud_moment(tmp_path, sample_config):
    from dataclasses import replace

    from immich_memories.generate import GenerationParams
    from immich_memories.generate_settings import build_assembly_settings
    from immich_memories.processing.assembly_config import AssemblyClip
    from immich_memories.processing.encoding_plan import HdrTransfer
    from immich_memories.processing.film_timeline import film_parts, lay_out
    from immich_memories.processing.unit_moments import UnitMoments
    from tests.conftest import make_clip

    sample_config.hardware.enabled = False
    sample_config.title_screens.enabled = False
    sample_config.effects.level = "light"
    clip = make_clip("cheer", duration=20)
    params = GenerationParams(
        [clip], tmp_path / "film.mp4", sample_config, clip_segments={"cheer": (8.0, 12.0)}
    )
    shot = AssemblyClip(tmp_path / "shot.mp4", 4.0, asset_id="cheer", input_seek=1.0)
    # WHY: the probe would open a video. These are only the cut's timings.
    with patch(
        "immich_memories.generate_settings.detect_dominant_hdr_transfer",
        return_value=HdrTransfer.NONE,
    ):
        settings = build_assembly_settings(params, [shot])
    title = AssemblyClip(tmp_path / "title.mp4", 3.0, is_title_screen=True)
    trimmed = replace(shot, input_seek=1.5, duration=3.5, sound_tail=0.5)
    sequence = [title, trimmed]
    settings.shot_times, _ = lay_out(sequence, ["fade"], 0.5, 30)
    settings.film_parts = film_parts(sequence, ["fade"], 0.5, 30)
    settings.note_sound_times(sequence)
    assert settings.film_parts[1]["sound"] == (8.5, 2.5, 4.0)

    for changed in (
        replace(trimmed, moments=UnitMoments()),
        replace(trimmed, cells=(shot, shot)),
        replace(trimmed, has_music=True),
        replace(trimmed, sound_off=True),
    ):
        settings.film_parts = film_parts([changed], [], 0.5)
        settings.note_sound_times([changed])
        assert "sound" not in settings.film_parts[0]


def _make_service(**overrides: object) -> AudioMixerService:
    overrides.setdefault("encoding_plan", standalone_assembly_encoding_plan())
    settings = AssemblySettings(**overrides)  # type: ignore[arg-type]
    return AudioMixerService(settings)


# ---------------------------------------------------------------------------
# Volume dB conversion
# ---------------------------------------------------------------------------


class TestVolumeDb:
    """Verify linear volume → dB conversion."""

    def test_unity_volume_is_zero_db(self) -> None:
        svc = _make_service(music_volume=1.0)
        assert svc._volume_db() == 0.0

    def test_half_volume_is_minus_six_db(self) -> None:
        svc = _make_service(music_volume=0.5)
        assert svc._volume_db() == pytest.approx(-6.0206, abs=0.01)

    def test_zero_volume_clamps_to_floor(self) -> None:
        svc = _make_service(music_volume=0.0)
        # floor is 0.01 → 20*log10(0.01) = -40 dB
        assert svc._volume_db() == pytest.approx(-40.0, abs=0.01)


# ---------------------------------------------------------------------------
# Strategy selection
# ---------------------------------------------------------------------------


class TestStrategySelection:
    """Verify add_music picks the right mixing strategy based on available stems."""

    @pytest.fixture()
    def stems_dir(self, tmp_path: Path) -> dict[str, Path]:
        """Create real stem files and return their paths."""
        paths: dict[str, Path] = {}
        for name in ("drums", "bass", "vocals", "other", "accompaniment"):
            p = tmp_path / f"{name}.wav"
            p.write_bytes(b"\x00" * 64)
            paths[name] = p
        return paths

    def test_four_stems_present_uses_4stem(
        self, stems_dir: dict[str, Path], tmp_path: Path
    ) -> None:
        svc = _make_service(
            music_path=tmp_path / "music.mp3",
            music_drums_path=stems_dir["drums"],
            music_bass_path=stems_dir["bass"],
            music_vocals_path=stems_dir["vocals"],
            music_other_path=stems_dir["other"],
        )
        with patch.object(svc, "_add_music_with_4stems", return_value=tmp_path / "out.mp4") as m4:
            result = svc.add_music(tmp_path / "video.mp4", tmp_path / "out.mp4")
        assert result == tmp_path / "out.mp4"
        # Verify correct stem paths were passed
        call_args = m4.call_args
        assert call_args[0][0] == tmp_path / "video.mp4"  # video_path
        assert call_args[0][2] == stems_dir["drums"]  # drums_path
        assert call_args[0][3] == stems_dir["bass"]  # bass_path

    def test_two_stems_present_uses_2stem(self, stems_dir: dict[str, Path], tmp_path: Path) -> None:
        svc = _make_service(
            music_path=tmp_path / "music.mp3",
            music_vocals_path=stems_dir["vocals"],
            music_accompaniment_path=stems_dir["accompaniment"],
        )
        with patch.object(svc, "_add_music_with_stems", return_value=tmp_path / "out.mp4") as m2:
            result = svc.add_music(tmp_path / "video.mp4", tmp_path / "out.mp4")
        assert result == tmp_path / "out.mp4"
        # Verify correct stem paths were passed
        call_args = m2.call_args
        assert call_args[0][0] == tmp_path / "video.mp4"  # video_path
        assert call_args[0][2] == stems_dir["vocals"]  # vocals_path
        assert call_args[0][3] == stems_dir["accompaniment"]  # accompaniment_path

    def test_no_stems_uses_simple(self, tmp_path: Path) -> None:
        svc = _make_service(music_path=tmp_path / "music.mp3")
        with patch.object(svc, "_add_music_simple", return_value=tmp_path / "out.mp4") as ms:
            result = svc.add_music(tmp_path / "video.mp4", tmp_path / "out.mp4")
        assert result == tmp_path / "out.mp4"
        # Verify video_path and output_path were forwarded
        call_args = ms.call_args
        assert call_args[0][0] == tmp_path / "video.mp4"
        assert call_args[0][1] == tmp_path / "out.mp4"

    def test_four_stems_one_missing_file_skips_4stem(
        self, stems_dir: dict[str, Path], tmp_path: Path
    ) -> None:
        # Remove one stem file so it doesn't exist on disk
        stems_dir["bass"].unlink()

        svc = _make_service(
            music_path=tmp_path / "music.mp3",
            music_drums_path=stems_dir["drums"],
            music_bass_path=stems_dir["bass"],  # path set but file gone
            music_vocals_path=stems_dir["vocals"],
            music_other_path=stems_dir["other"],
            music_accompaniment_path=stems_dir["accompaniment"],
        )
        # Should fall through to 2-stem since vocals + accompaniment exist
        with patch.object(svc, "_add_music_with_stems", return_value=tmp_path / "out.mp4") as m2:
            result = svc.add_music(tmp_path / "video.mp4", tmp_path / "out.mp4")
        assert result == tmp_path / "out.mp4"
        # Verify 2-stem got the correct vocals + accompaniment paths
        call_args = m2.call_args
        assert call_args[0][2] == stems_dir["vocals"]
        assert call_args[0][3] == stems_dir["accompaniment"]

    def test_stems_path_none_skips_that_strategy(self, tmp_path: Path) -> None:
        svc = _make_service(
            music_path=tmp_path / "music.mp3",
            music_vocals_path=None,
            music_accompaniment_path=None,
        )
        with patch.object(svc, "_add_music_simple", return_value=tmp_path / "out.mp4"):
            result = svc.add_music(tmp_path / "video.mp4", tmp_path / "out.mp4")
        assert result == tmp_path / "out.mp4"

    def test_four_stems_preferred_over_two_stems(
        self, stems_dir: dict[str, Path], tmp_path: Path
    ) -> None:
        """When both 4-stem and 2-stem are available, 4-stem wins."""
        svc = _make_service(
            music_path=tmp_path / "music.mp3",
            music_drums_path=stems_dir["drums"],
            music_bass_path=stems_dir["bass"],
            music_vocals_path=stems_dir["vocals"],
            music_other_path=stems_dir["other"],
            music_accompaniment_path=stems_dir["accompaniment"],
        )
        with (
            patch.object(svc, "_add_music_with_4stems", return_value=tmp_path / "out.mp4") as m4,
            patch.object(svc, "_add_music_with_stems", return_value=tmp_path / "out.mp4") as m2,
        ):
            result = svc.add_music(tmp_path / "video.mp4", tmp_path / "out.mp4")
        assert result == tmp_path / "out.mp4"
        # 4-stem is preferred — 2-stem must NOT be called
        m4.assert_called_once()
        m2.assert_not_called()


# ---------------------------------------------------------------------------
# Fallback on failure
# ---------------------------------------------------------------------------


class TestFallbackBehavior:
    """Verify graceful degradation when stem-based mixing fails."""

    @pytest.fixture()
    def stems_dir(self, tmp_path: Path) -> dict[str, Path]:
        paths: dict[str, Path] = {}
        for name in ("drums", "bass", "vocals", "other", "accompaniment"):
            p = tmp_path / f"{name}.wav"
            p.write_bytes(b"\x00" * 64)
            paths[name] = p
        return paths

    def test_4stem_failure_falls_back_to_simple(
        self, stems_dir: dict[str, Path], tmp_path: Path
    ) -> None:
        svc = _make_service(
            music_path=tmp_path / "music.mp3",
            music_drums_path=stems_dir["drums"],
            music_bass_path=stems_dir["bass"],
            music_vocals_path=stems_dir["vocals"],
            music_other_path=stems_dir["other"],
        )
        with (
            patch(
                "immich_memories.processing.audio_mixer_service.AudioMixerService._add_music_simple",
                return_value=tmp_path / "out.mp4",
            ) as mock_simple,
            patch(
                "immich_memories.audio.mixer_helpers.mix_audio_with_4stem_ducking",
                side_effect=OSError("FFmpeg failed"),
            ),
        ):
            result = svc.add_music(tmp_path / "video.mp4", tmp_path / "out.mp4")
        # Fallback IS behavior: 4-stem failure must still produce valid output
        assert result == tmp_path / "out.mp4"
        mock_simple.assert_called_once()

    def test_2stem_failure_falls_back_to_simple(
        self, stems_dir: dict[str, Path], tmp_path: Path
    ) -> None:
        svc = _make_service(
            music_path=tmp_path / "music.mp3",
            music_vocals_path=stems_dir["vocals"],
            music_accompaniment_path=stems_dir["accompaniment"],
        )
        with (
            patch(
                "immich_memories.processing.audio_mixer_service.AudioMixerService._add_music_simple",
                return_value=tmp_path / "out.mp4",
            ) as mock_simple,
            patch(
                "immich_memories.audio.mixer_helpers.mix_audio_with_stem_ducking",
                side_effect=OSError("FFmpeg failed"),
            ),
        ):
            result = svc.add_music(tmp_path / "video.mp4", tmp_path / "out.mp4")
        mock_simple.assert_called_once()
        assert result == tmp_path / "out.mp4"

    def test_simple_mix_ffmpeg_failure_returns_original(self, tmp_path: Path) -> None:
        video = tmp_path / "video.mp4"
        video.write_bytes(b"\x00" * 64)
        music = tmp_path / "music.mp3"
        music.write_bytes(b"\x00" * 64)

        svc = _make_service(music_path=music, music_volume=0.3)
        failed = subprocess.CalledProcessError(1, "ffmpeg", stderr=b"some error")

        with (
            patch(f"{SERVICE}.get_video_duration", return_value=30.0),  # WHY: ffprobe boundary
            patch("subprocess.run", side_effect=failed),  # WHY: replaces FFmpeg subprocess
        ):
            result = svc._add_music_simple(video, tmp_path / "out.mp4")
        assert result == video


# ---------------------------------------------------------------------------
# Simple mixing FFmpeg command
# ---------------------------------------------------------------------------


class TestSimpleMixing:
    """Verify simple mixing builds correct FFmpeg commands."""

    @pytest.fixture(autouse=True)
    def _film_length(self) -> Iterator[None]:
        # WHY: ffprobe is the duration boundary; there is no film here
        with patch(f"{SERVICE}.get_video_duration", return_value=30.0):
            yield

    @pytest.fixture()
    def music_path(self, tmp_path: Path) -> Path:
        p = tmp_path / "music.mp3"
        p.write_bytes(b"\x00" * 64)
        return p

    def test_builds_ffmpeg_command_with_volume_filter(
        self, tmp_path: Path, music_path: Path
    ) -> None:
        svc = _make_service(music_path=music_path, music_volume=0.4)
        mock_result = MagicMock(returncode=0, stdout="", stderr="I: -16.0 LUFS")

        with patch("subprocess.run", return_value=mock_result) as mock_run:  # WHY: replaces FFmpeg
            svc._add_music_simple(tmp_path / "video.mp4", tmp_path / "out.mp4")

        cmd = mock_run.call_args_list[1].args[0]
        assert cmd[0] == "ffmpeg"
        assert "-filter_complex" in cmd
        filter_idx = cmd.index("-filter_complex") + 1
        assert "volume=0.4" in cmd[filter_idx]
        assert "amix=inputs=2" in cmd[filter_idx]

    def test_music_volume_flows_into_filter(self, tmp_path: Path, music_path: Path) -> None:
        svc = _make_service(music_path=music_path, music_volume=0.7)
        mock_result = MagicMock(returncode=0, stdout="", stderr="I: -16.0 LUFS")

        with patch("subprocess.run", return_value=mock_result) as mock_run:  # WHY: replaces FFmpeg
            svc._add_music_simple(tmp_path / "video.mp4", tmp_path / "out.mp4")

        cmd = mock_run.call_args_list[1].args[0]
        filter_idx = cmd.index("-filter_complex") + 1
        assert "volume=0.7" in cmd[filter_idx]

    def test_same_input_output_uses_temp_file(self, tmp_path: Path, music_path: Path) -> None:
        video = tmp_path / "video.mp4"
        svc = _make_service(music_path=music_path, music_volume=0.3)
        mock_result = MagicMock(returncode=0, stdout="", stderr="I: -16.0 LUFS")

        with (
            patch("subprocess.run", return_value=mock_result) as mock_run,  # WHY: replaces FFmpeg
            patch("shutil.move") as mock_move,
        ):
            result = svc._add_music_simple(video, video)

        # FFmpeg should write to a temp file, not the input
        cmd = mock_run.call_args_list[1].args[0]
        output_arg = cmd[-1]
        assert output_arg != str(video)
        assert output_arg.endswith(".temp.mp4")
        # Then shutil.move copies temp → final
        mock_move.assert_called_once()
        assert result == video

    def test_same_prores_output_keeps_mov_temp_container(
        self, tmp_path: Path, music_path: Path
    ) -> None:
        video = tmp_path / "video.mov"
        svc = _make_service(music_path=music_path, music_volume=0.3)
        mock_result = MagicMock(returncode=0, stdout="", stderr="I: -16.0 LUFS")

        with (
            patch("subprocess.run", return_value=mock_result) as mock_run,
            patch("shutil.move"),
        ):
            svc._add_music_simple(video, video)

        assert mock_run.call_args_list[1].args[0][-1].endswith(".temp.mov")

    def test_returns_output_path_on_success(self, tmp_path: Path, music_path: Path) -> None:
        svc = _make_service(music_path=music_path, music_volume=0.3)
        mock_result = MagicMock(returncode=0, stdout="", stderr="I: -16.0 LUFS")

        with patch("subprocess.run", return_value=mock_result):  # WHY: replaces FFmpeg subprocess
            result = svc._add_music_simple(tmp_path / "video.mp4", tmp_path / "out.mp4")
        assert result == tmp_path / "out.mp4"
