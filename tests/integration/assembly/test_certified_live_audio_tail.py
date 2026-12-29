"""Complete Live video may finish before its independently decoded audio track."""

import json
import struct
import subprocess
from pathlib import Path

import numpy as np
import pytest

from immich_memories import generate_downloads as downloads
from immich_memories.processing import editorial_live_render as certified
from immich_memories.processing.live_material import LiveRenderMaterial, LiveSourceEntry
from tests.integration.assembly.test_certified_live_quantization import _certified_clip
from tests.integration.conftest import requires_ffmpeg

pytestmark = [pytest.mark.integration, requires_ffmpeg]


def _audio_tail_source(path: Path, *, color: str = "red", frequency: int = 440) -> Path:
    video, audio = path.with_suffix(".video.mov"), path.with_suffix(".wav")
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
            f"color=c={color}:size=160x120:rate=30", "-frames:v", "60",
            "-c:v", "libx264", "-bf", "0", "-pix_fmt", "yuv420p",
            "-video_track_timescale", "600", str(video),
        ], check=True,
    )  # fmt: skip
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-t", "2.4", "-i",
            f"sine=frequency={frequency}:sample_rate=48000", "-c:a", "pcm_s16le", str(audio),
        ], check=True,
    )  # fmt: skip
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-i", str(video), "-i", str(audio),
            "-c", "copy", "-video_track_timescale", "600", str(path),
        ], check=True,
    )  # fmt: skip
    return path


def _decode_streams(path):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-map", "0:v:0",
         "-map", "0:a:0", "-f", "null", "-"], check=True, capture_output=True,
    )  # fmt: skip
    return json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", str(path)]
        )
    )["streams"]


def _assert_audio_ends_on_frame(seconds: float, *, frames: int, rate: int = 30) -> None:
    """The audio's visible end is the picture's last frame boundary, on either MP4 clock.

    FFmpeg 6 keeps the edit on a millisecond movie clock, so the end floors to
    the millisecond inside the last frame; FFmpeg 9 uses the track's own sample
    clock and keeps it exact. The seam is the same either way.
    """
    boundary = frames / rate
    assert boundary - 1 / 1000 - 1 / 48000 <= seconds <= boundary + 1 / 48000


def test_complete_video_holds_its_final_frame_through_verified_audio_tail(tmp_path):
    source = _audio_tail_source(tmp_path / "companion.mov")
    material = LiveRenderMaterial((LiveSourceEntry("still", "video", 0.0, 0.0, 2.4),))

    merged = certified.render_certified_live(
        _certified_clip(material), [source], tmp_path,
        merge=downloads._try_merge_burst, hardware_enabled=False,
    )  # fmt: skip

    record = json.loads(merged.with_suffix(".json").read_text())
    timing = record["frame_quantization"]["sources"][0]
    proof = timing["audio_tail_hold"]
    assert proof["video_decoded_frames"] == proof["video_declared_frames"] == 60
    assert proof["video_end_seconds"] == 2.0
    assert proof["audio_end_seconds"] == 2.4
    assert proof["audio_decoded_samples"] == 115200
    assert proof["hold_seconds"] == pytest.approx(0.4)
    video, audio = _decode_streams(merged)
    assert int(video["nb_read_frames"]) == 72
    assert float(video["duration"]) == pytest.approx(2.4)
    assert float(audio["duration"]) == pytest.approx(2.4, abs=1 / 48000)
    assert record["frame_quantization"]["final_frame_hold"] is None


def test_first_segment_audio_tail_keeps_the_next_segment_at_its_certified_start(tmp_path):
    first = _audio_tail_source(tmp_path / "red.mov")
    second = _audio_tail_source(tmp_path / "blue.mov", color="blue", frequency=880)
    material = LiveRenderMaterial(
        (
            LiveSourceEntry("still-a", "video-a", 0.0, 0.0, 2.4),
            LiveSourceEntry("still-b", "video-b", 1.0, 0.0, 1.0),
        )
    )

    merged = certified.render_certified_live(
        _certified_clip(material), [first, second], tmp_path,
        merge=downloads._try_merge_burst, hardware_enabled=False,
    )  # fmt: skip

    # Independently decode every output frame. The first blue frame belongs at
    # 2.4 s, after 72 red frames; a final-only hold would move it 0.4 s earlier.
    pixels = subprocess.check_output([
        "ffmpeg", "-v", "error", "-xerror", "-i", str(merged),
        "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])  # fmt: skip
    frames = [pixels[index : index + 3] for index in range(0, len(pixels), 3)]
    assert len(frames) == 102
    assert all(red > blue + 100 for red, _green, blue in frames[:72])
    assert all(blue > red + 100 for red, _green, blue in frames[72:])
    video, audio = _decode_streams(merged)
    assert float(video["duration"]) == pytest.approx(3.4)
    assert float(audio["duration"]) == pytest.approx(3.4, abs=1 / 48000)
    pcm = subprocess.check_output([
        "ffmpeg", "-v", "error", "-xerror", "-i", str(merged), "-map", "0:a:0",
        "-ac", "1", "-ar", "48000", "-f", "s16le", "-",
    ])  # fmt: skip
    samples = np.frombuffer(pcm, dtype="<i2")
    for start, expected in [(2.2, 440), (2.5, 880)]:
        window = samples[round(start * 48000) : round((start + 0.05) * 48000)]
        frequency = np.count_nonzero((window[:-1] <= 0) & (window[1:] > 0)) / 0.05
        assert frequency == pytest.approx(expected, abs=20)


def test_audio_tail_cannot_authorize_material_after_actual_audio_end(tmp_path):
    source = _audio_tail_source(tmp_path / "companion.mov")
    material = LiveRenderMaterial((LiveSourceEntry("still", "video", 0.0, 0.0, 2.5),))
    with pytest.raises(ValueError, match="exceeds actual video source"):
        certified.render_certified_live(
            _certified_clip(material), [source], tmp_path,
            merge=downloads._try_merge_burst, hardware_enabled=False,
        )  # fmt: skip


@pytest.mark.parametrize("audio_end", [1.99, 2.03, 2.4])
def test_certified_held_segment_keeps_its_picture_and_audio_boundary(tmp_path, audio_end):
    primary = _audio_tail_source(tmp_path / "primary.mov")
    auxiliary, audio = tmp_path / "auxiliary.mov", tmp_path / "short.wav"
    subprocess.run([
        "ffmpeg", "-v", "error", "-i", str(primary), "-map", "0:v:0",
        "-vf", "tpad=stop_mode=clone:stop_duration=0.03333333333333333",
        "-r", "30", "-frames:v", "61", "-c:v", "libx264", "-bf", "0",
        "-video_track_timescale", "600", str(auxiliary),
    ], check=True)  # fmt: skip
    # Stream-copy remuxing B-frames gives this auxiliary track a shorter edit
    # endpoint on FFmpeg 7. The fixture needs an exact 61-frame display bound.
    subprocess.run([
        "ffmpeg", "-v", "error", "-i", str(primary), "-map", "0:a:0",
        "-af", f"atrim=end={audio_end}", "-c:a", "pcm_s16le", str(audio),
    ], check=True)  # fmt: skip
    first = tmp_path / "multitrack.mov"
    subprocess.run([
        "ffmpeg", "-v", "error", "-i", str(primary), "-i", str(auxiliary),
        "-i", str(audio), "-map", "0:v:0", "-map", "1:v:0", "-map", "2:a:0",
        "-c", "copy", "-video_track_timescale", "600", str(first),
    ], check=True)  # fmt: skip
    second = _audio_tail_source(tmp_path / "blue.mov", color="blue", frequency=880)
    material = LiveRenderMaterial(
        (
            LiveSourceEntry("still-a", "video-a", 0.0, 0.0, 2.02),
            LiveSourceEntry("still-b", "video-b", 1.0, 0.0, 1.0),
        )
    )

    merged = certified.render_certified_live(
        _certified_clip(material), [first, second], tmp_path,
        merge=downloads._try_merge_burst, hardware_enabled=False,
    )  # fmt: skip

    record = json.loads(merged.with_suffix(".json").read_text())
    timing = record["frame_quantization"]["sources"][0]
    proof = timing["last_frame_hold"]
    assert proof["video_end_seconds"] == 2.0
    assert proof["observed_interval_ticks"] == 20
    assert "audio_tail_hold" not in timing
    assert proof["selected_end_seconds"] == 2.02
    pixels = subprocess.check_output([
        "ffmpeg", "-v", "error", "-xerror", "-i", str(merged),
        "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])  # fmt: skip
    frames = [pixels[i : i + 3] for i in range(0, len(pixels), 3)]
    assert len(frames) == 91
    assert all(red > blue + 100 for red, _green, blue in frames[:61])
    assert all(blue > red + 100 for red, _green, blue in frames[61:])
    video, audio_stream = _decode_streams(merged)
    assert int(video["nb_read_frames"]) == 91
    _assert_audio_ends_on_frame(float(audio_stream["duration"]), frames=91)
    pcm = subprocess.check_output([
        "ffmpeg", "-v", "error", "-xerror", "-i", str(merged), "-map", "0:a:0",
        "-ac", "1", "-ar", "48000", "-f", "s16le", "-",
    ])  # fmt: skip
    samples = np.frombuffer(pcm, dtype="<i2")
    if audio_end == 1.99:
        silence = samples[round(2.005 * 48000) : round(2.025 * 48000)]
        assert np.sqrt(np.mean(silence.astype(float) ** 2)) < 150
    tone = samples[round(2.04 * 48000) : round(2.09 * 48000)]
    frequency = np.count_nonzero((tone[:-1] <= 0) & (tone[1:] > 0)) / 0.05
    assert frequency == pytest.approx(880, abs=20)


def test_a_stored_length_a_little_past_the_file_still_plays(tmp_path):
    """Picture, sound and container all end at 2.0 s, and Immich says 2.02."""
    source = tmp_path / "short.mov"
    subprocess.run([
        "ffmpeg", "-v", "error", "-i", str(_audio_tail_source(tmp_path / "long.mov")),
        "-map", "0", "-t", "2.0", "-c", "copy", "-video_track_timescale", "600", str(source),
    ], check=True)  # fmt: skip
    material = LiveRenderMaterial((LiveSourceEntry("still", "video", 0.0, 0.0, 2.02),))

    merged = certified.render_certified_live(
        _certified_clip(material), [source], tmp_path,
        merge=downloads._try_merge_burst, hardware_enabled=False,
    )  # fmt: skip

    video, _audio = _decode_streams(merged)
    # The 60 pictures of the file and the last one once more.
    assert int(video["nb_read_frames"]) == 61


def test_decoded_audio_outside_its_visible_edit_cannot_authorize_a_hold(tmp_path):
    source = _audio_tail_source(tmp_path / "audio-edit.mov")
    data = bytearray(source.read_bytes())
    first_edit = data.index(b"elst")
    audio_edit = data.index(b"elst", first_edit + 4)
    movie = data.index(b"mvhd")
    assert data[audio_edit + 4] == 0
    timescale = struct.unpack_from(">I", data, movie + 16)[0]
    struct.pack_into(">I", data, audio_edit + 12, round(2.3 * timescale))
    source.write_bytes(data)
    material = LiveRenderMaterial((LiveSourceEntry("still", "video", 0.0, 0.0, 2.3005),))

    with pytest.raises(ValueError, match="exceeds actual video source"):
        certified.render_certified_live(
            _certified_clip(material), [source], tmp_path,
            merge=downloads._try_merge_burst, hardware_enabled=False,
        )  # fmt: skip


def test_valid_video_edit_counts_reference_samples_without_displaying_them(tmp_path):
    source = _audio_tail_source(tmp_path / "valid-edit.mov")
    data = bytearray(source.read_bytes())
    edit, movie = data.index(b"elst"), data.index(b"mvhd")
    timescale = struct.unpack_from(">I", data, movie + 16)[0]
    struct.pack_into(">I", data, edit + 12, round(1.9 * timescale))
    source.write_bytes(data)
    material = LiveRenderMaterial((LiveSourceEntry("still", "video", 0.0, 0.0, 2.4),))

    merged = certified.render_certified_live(
        _certified_clip(material), [source], tmp_path,
        merge=downloads._try_merge_burst, hardware_enabled=False,
    )  # fmt: skip

    proof = json.loads(merged.with_suffix(".json").read_text())["frame_quantization"]["sources"][0][
        "audio_tail_hold"
    ]
    assert proof["video_compressed_packets"] == 60
    assert proof["video_visible_packets"] == proof["video_decoded_frames"] == 57
    assert proof["video_end_seconds"] == 1.9
    video, audio = _decode_streams(merged)
    assert int(video["nb_read_frames"]) == 72
    assert float(audio["duration"]) == pytest.approx(2.4, abs=1 / 48000)


@pytest.mark.parametrize("invalid", ["missing-audio", "corrupt-visible-sample"])
def test_audio_tail_needs_audio_and_every_declared_visible_video_sample(tmp_path, invalid):
    source = _audio_tail_source(tmp_path / "source.mov")
    if invalid == "missing-audio":
        target = tmp_path / "silent.mov"
        subprocess.run([
            "ffmpeg", "-v", "error", "-i", str(source), "-map", "0:v:0",
            "-c", "copy", str(target),
        ], check=True)  # fmt: skip
        source = target
    else:
        data = bytearray(source.read_bytes())
        packets = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_packets",
            "-show_entries", "packet=pos,size", "-of", "json", str(source),
        ]))["packets"]  # fmt: skip
        packet = packets[30]
        start, size = int(packet["pos"]), int(packet["size"])
        data[start : start + size] = bytes(size)
        source.write_bytes(data)
    material = LiveRenderMaterial((LiveSourceEntry("still", "video", 0.0, 0.0, 2.4),))

    with pytest.raises(ValueError, match="exceeds actual video source"):
        certified.render_certified_live(
            _certified_clip(material), [source], tmp_path,
            merge=downloads._try_merge_burst, hardware_enabled=False,
        )  # fmt: skip


def _clocked_tone_source(path, color, frequency, rate, audio_end, *, irregular=False):
    video, audio = path.with_suffix(".video.mov"), path.with_suffix(".wav")
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c={color}:size=160x120:rate={rate}",
        "-frames:v",
        str(rate * 2),
    ]
    if irregular:
        command += ["-vf", "setpts=(N+gte(N\\,30))/(30*TB)", "-fps_mode", "vfr"]
    subprocess.run(command + [
        "-c:v", "libx264", "-bf", "0", "-pix_fmt", "yuv420p",
        "-video_track_timescale", "600", str(video),
    ], check=True)  # fmt: skip
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-t", str(audio_end), "-i",
        f"sine=frequency={frequency}:sample_rate=48000", "-c:a", "pcm_s16le", str(audio),
    ], check=True)  # fmt: skip
    subprocess.run([
        "ffmpeg", "-v", "error", "-i", str(video), "-i", str(audio), "-c", "copy",
        "-video_track_timescale", "600", str(path),
    ], check=True)  # fmt: skip
    return path


def test_certified_segments_share_picture_and_tone_seams_on_their_source_grid(tmp_path):
    first = _clocked_tone_source(tmp_path / "red.mov", "red", 440, 15, "2.066667")
    second = _clocked_tone_source(
        tmp_path / "blue.mov", "blue", 880, 30, "2.033333", irregular=True
    )
    third = _clocked_tone_source(tmp_path / "green.mov", "lime", 1320, 30, "2.0")
    material = LiveRenderMaterial(
        (
            LiveSourceEntry("still-a", "video-a", 0.0, 0.0, 2.067),
            LiveSourceEntry("still-b", "video-b", 1.0, 0.0, 1.0),
            LiveSourceEntry("still-c", "video-c", 2.0, 0.0, 1.0),
        )
    )
    merged = certified.render_certified_live(
        _certified_clip(material), [first, second, third], tmp_path,
        merge=downloads._try_merge_burst, hardware_enabled=False,
    )  # fmt: skip
    record = json.loads(merged.with_suffix(".json").read_text())
    timing = record["frame_quantization"]["sources"]
    assert timing[0]["boundary"] == "millisecond-container-end-within-final-source-frame"
    assert [r["quantized_segment"]["frames"] for r in timing] == [63, 31, 30]
    assert record["frame_quantization"]["final_frame_hold"] is None
    pixels = subprocess.check_output([
        "ffmpeg", "-v", "error", "-xerror", "-i", str(merged),
        "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])  # fmt: skip
    frames = np.frombuffer(pixels, dtype=np.uint8).reshape(-1, 3).astype(int)
    assert len(frames) == 124
    assert np.all(frames[:63, 0] > frames[:63, 2] + 100)
    assert np.all(frames[63:94, 2] > frames[63:94, 0] + 100)
    assert np.all(frames[94:, 1] > frames[94:, 0] + 100)
    video, audio = _decode_streams(merged)
    assert float(video["duration"]) == pytest.approx(124 / 30)
    _assert_audio_ends_on_frame(float(audio["duration"]), frames=124)
    pcm = subprocess.check_output([
        "ffmpeg", "-v", "error", "-xerror", "-i", str(merged), "-map", "0:a:0",
        "-ac", "1", "-ar", "48000", "-f", "s16le", "-",
    ])  # fmt: skip
    samples = np.frombuffer(pcm, dtype="<i2")
    for start, expected in [(2.145, 880), (3.17, 1320)]:
        window = samples[round(start * 48000) : round((start + 0.05) * 48000)]
        frequency = np.count_nonzero((window[:-1] <= 0) & (window[1:] > 0)) / 0.05
        assert frequency == pytest.approx(expected, abs=20)
    # The interior blue cut has one extra grid frame, independently of a source tail.
    silence = samples[round(3.11 * 48000) : round(3.125 * 48000)]
    assert np.sqrt(np.mean(silence.astype(float) ** 2)) < 150


def test_first_kept_picture_offset_preserves_the_selected_audio_span(tmp_path):
    first = _clocked_tone_source(tmp_path / "red.mov", "red", 440, 30, "2.0")
    second = _clocked_tone_source(tmp_path / "blue.mov", "blue", 880, 30, "2.0")
    material = LiveRenderMaterial(
        (
            LiveSourceEntry("still-a", "video-a", 0.0, 0.0, 1.0),
            LiveSourceEntry("still-b", "video-b", 1.0, 0.001, 1.0),
        )
    )
    merged = certified.render_certified_live(
        _certified_clip(material), [first, second], tmp_path,
        merge=downloads._try_merge_burst, hardware_enabled=False,
    )  # fmt: skip
    record = json.loads(merged.with_suffix(".json").read_text())
    boundary = record["frame_quantization"]["sources"][1]["certified_segment_boundary"]
    assert boundary["packet_grid_frames"] == 29
    assert boundary["selected_interval_ticks"] == 599
    assert boundary["target_frames"] == 30
    assert record["frame_quantization"]["final_frame_hold"] is None
    video, audio = _decode_streams(merged)
    assert int(video["nb_read_frames"]) == 60
    assert float(video["duration"]) == float(audio["duration"]) == 2.0


@pytest.mark.parametrize("start,selected_samples", [(0.0, 99216), (0.0001, 99211)])
def test_audio_sample_clock_cannot_outlive_its_shared_segment_grid(
    tmp_path, start, selected_samples
):
    first = _clocked_tone_source(tmp_path / "red.mov", "red", 440, 15, "2.4")
    second = _clocked_tone_source(tmp_path / "blue.mov", "blue", 880, 30, "2.0")
    original_pcm = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(first), "-map", "0:a:0",
        "-af", f"atrim=start={start}:end=2.067,asetpts=PTS-STARTPTS",
        "-ac", "1", "-ar", "48000", "-f", "s16le", "-",
    ])  # fmt: skip
    assert len(original_pcm) // 2 == selected_samples
    material = LiveRenderMaterial(
        (
            LiveSourceEntry("still-a", "video-a", 0.0, start, 2.067),
            LiveSourceEntry("still-b", "video-b", 1.0, 0.0, 1.0),
        )
    )
    merged = certified.render_certified_live(
        _certified_clip(material), [first, second], tmp_path,
        merge=downloads._try_merge_burst, hardware_enabled=False,
    )  # fmt: skip
    record = json.loads(merged.with_suffix(".json").read_text())
    rows = record["frame_quantization"]["sources"]
    assert [row["quantized_segment"]["frames"] for row in rows] == [63, 30]
    boundary = rows[0]["certified_segment_boundary"]
    assert boundary["selected_interval_frames"] == 62
    assert boundary["audio_selected_samples"] == selected_samples
    assert boundary["audio_sample_rate"] == 48000
    assert boundary["audio_selected_frames"] == 63
    assert record["frame_quantization"]["final_frame_hold"] is None
    pixels = subprocess.check_output([
        "ffmpeg", "-v", "error", "-xerror", "-i", str(merged),
        "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])  # fmt: skip
    frames = np.frombuffer(pixels, dtype=np.uint8).reshape(-1, 3).astype(int)
    assert len(frames) == 93
    assert np.all(frames[:63, 0] > frames[:63, 2] + 100)
    assert np.all(frames[63:, 2] > frames[63:, 0] + 100)
    video, audio = _decode_streams(merged)
    assert float(video["duration"]) == float(audio["duration"]) == 3.1
