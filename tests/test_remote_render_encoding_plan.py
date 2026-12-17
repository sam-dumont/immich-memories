"""The encoding plan a render worker reports reads back as the plan it rendered with."""

import json
from dataclasses import asdict

import pytest

from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec
from immich_memories.processing.remote_render import _encoding_plan


def _as_the_worker_sends_it(plan: EncodingPlan) -> dict:
    """The worker's `_plan_record` shape, through JSON as it crosses the wire."""
    record = {
        **asdict(plan),
        "codec": plan.codec.value,
        "target_transfer": plan.target_transfer.value,
        "encoder_args": list(plan.encoder_args),
        "codec_substituted_from": (
            plan.codec_substituted_from.value if plan.codec_substituted_from else None
        ),
    }
    return json.loads(json.dumps(record))


@pytest.mark.parametrize("substituted_from", [None, OutputCodec.H264])
def test_the_reported_plan_reads_back_unchanged(substituted_from: OutputCodec | None) -> None:
    plan = EncodingPlan(
        codec=OutputCodec.H265,
        encoder="hevc_vaapi",
        encoder_args=("-qp", "22"),
        target_transfer=HdrTransfer.NONE,
        tone_map_to_sdr=True,
        pixel_format="yuv420p",
        container="mp4",
        crf=20,
        codec_substituted_from=substituted_from,
    )

    assert _encoding_plan(_as_the_worker_sends_it(plan)) == plan
