"""libx265 keeps as many lookahead frames as the memory budget holds at the output size (#1527), and one frame thread."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from immich_memories.processing import memory_budget
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.memory_budget import x265_lookahead
from immich_memories.processing.streaming_assembler import StreamingEncoder

GIB = 2**30
FOUR_K = 2160 * 3840
HD = 1080 * 1920


@pytest.mark.parametrize(
    ("gigabytes", "pixels", "frames"),
    [
        (2, FOUR_K, 5),
        (3, FOUR_K, 5),
        (4, FOUR_K, 10),
        (8, FOUR_K, None),
        (16, FOUR_K, None),
        (2, HD, None),
        (3, HD, None),
        (4, HD, None),
        (8, HD, None),
        (16, HD, None),
    ],
)
def test_the_lookahead_follows_the_budget_and_the_frame_size(gigabytes, pixels, frames):
    assert x265_lookahead(gigabytes * GIB, pixels=pixels) == frames


def test_unknown_memory_keeps_the_default():
    assert x265_lookahead(None, pixels=FOUR_K) is None


@pytest.fixture
def container(tmp_path, monkeypatch):
    """A cgroup limit read from a tmp file, below any real machine's RAM."""

    def limit(gigabytes: int) -> None:
        (tmp_path / "memory.max").write_text(f"{gigabytes * GIB}\n")
        monkeypatch.setattr(memory_budget, "_CGROUP", tmp_path)

    yield limit


def _started_encode(monkeypatch, tmp_path, encoder: str, width: int, height: int) -> list[str]:
    started: list[list[str]] = []

    def launch(cmd, **_kwargs):
        started.append(cmd)
        raise OSError("not started")

    # WHY: the ffmpeg process is the boundary; the test reads the command it is given.
    monkeypatch.setattr(subprocess, "Popen", launch)
    plan = EncodingPlan(
        OutputCodec.H265,
        encoder,
        ("-preset", "medium", "-crf", "20"),
        HdrTransfer.HLG,
        False,
        "yuv420p10le" if encoder == "libx265" else "p010le",
        "mp4",
    )
    with pytest.raises(OSError, match="not started"):
        StreamingEncoder(Path(tmp_path / "film.mp4"), width, height, 30, plan).start()
    return started[0]


def test_a_4k_software_encode_on_4_gb_carries_a_lookahead_of_10(tmp_path, monkeypatch, container):
    container(4)
    cmd = _started_encode(monkeypatch, tmp_path, "libx265", 2160, 3840)
    assert cmd[cmd.index("-x265-params") + 1] == "frame-threads=1:rc-lookahead=10"
    assert cmd.index("-x265-params") > cmd.index("libx265")


def test_a_1080p_encode_keeps_the_default_on_the_same_box(tmp_path, monkeypatch, container):
    container(4)
    cmd = _started_encode(monkeypatch, tmp_path, "libx265", 1080, 1920)
    assert cmd[cmd.index("-x265-params") + 1] == "frame-threads=1"


def test_x265_works_on_one_frame_at_a_time_whatever_the_cpu_count():
    """More frame threads crash now and then: x265 loses their turns when its lookahead runs dry."""
    from immich_memories.processing.clip_encoder import encoder_args_for_plan
    from immich_memories.processing.ffmpeg_threads import with_cpu_threads

    plan = EncodingPlan(
        OutputCodec.H265, "libx265", ("-preset", "medium", "-crf", "20"), HdrTransfer.HLG,
        False, "yuv420p10le", "mp4",
    )  # fmt: skip
    source = ["ffmpeg", "-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30", "-frames:v", "5"]
    film = [*source, *encoder_args_for_plan(plan, frame_size=(1080, 1920)), "-f", "null", "-"]

    said = subprocess.run(  # noqa: S603
        with_cpu_threads(film, cpus=8), capture_output=True, text=True, check=True
    ).stderr

    threads = next(line for line in said.splitlines() if "frame threads / pool features" in line)
    assert threads.split(" : ")[1].startswith("1 / wpp")


def test_a_hardware_encode_is_untouched(tmp_path, monkeypatch, container):
    container(2)
    cmd = _started_encode(monkeypatch, tmp_path, "hevc_videotoolbox", 2160, 3840)
    assert "-x265-params" not in cmd
    assert not any("rc-lookahead" in part for part in cmd)


def test_parallel_sources_share_encoder_budget_without_leaking_into_assembly(container):
    from contextlib import nullcontext

    from immich_memories.processing.clip_encoder import encoder_args_for_plan
    from immich_memories.processing.encoding_plan import (
        EncodingRequest,
        HdrMode,
        OutputCodec,
        resolve_encoding_plan,
    )
    from immich_memories.processing.hardware import HWAccelCapabilities
    from immich_memories.processing.source_preparation import prepare_sources

    container(8)
    plan = resolve_encoding_plan(
        EncodingRequest(OutputCodec.H265, HdrMode.HDR, False, "fast", 18, "mp4", "strict"),
        HWAccelCapabilities(),
        input_has_hdr=True,
    )
    outside = encoder_args_for_plan(plan)
    assert outside[outside.index("-x265-params") + 1] == "frame-threads=1"
    prepared = list(
        prepare_sources(
            ["first", "second"],
            client=lambda: nullcontext(None),
            workers=2,
            prepare=lambda _client, _source: encoder_args_for_plan(plan),
        )
    )
    assert len(prepared) == 2
    for _index, args in prepared:
        assert "-x265-params" in args
        params = args[args.index("-x265-params") + 1]
        assert "rc-lookahead=5" in params
        assert "frame-threads=1" in params
    assert encoder_args_for_plan(plan) == outside
