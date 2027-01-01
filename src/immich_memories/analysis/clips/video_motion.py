"""A real video's measured motion, read off the frames the exposure head already sampled.

A Live Photo's motion sentence counts only once its clip measured motion (#1118), but a real
video counted as moving by what it is: a caption of an action on a clip of an empty room was
trusted as evidence. The residual is the Live Photo one (median-flow optical flow with the
camera's own motion taken away), run on the eight frames `detector_frames` samples across the
clip for the exposure and frame heads. No playback is fetched for it.

The frames sit seconds apart rather than a twelfth of a Live Photo apart, so the number is
banked under its own producer and never answers for a Live Photo's, nor the other way round.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from immich_memories.analysis.clips.bound_sample import source_metadata_digest
from immich_memories.analysis.clips.motion_facts import flow_residual
from immich_memories.analysis.corpus.video_displays import fixed_display
from immich_memories.api.models import Asset
from immich_memories.db import Store
from immich_memories.store.cut_measurements import (
    PendingMeasurements,
    banked_motion_residuals,
)

VIDEO_METHOD = "median-flow-v1-detector-frames-320x240"
VIDEO_RESIDUAL_PRODUCER = f"motion-residual-v1@{VIDEO_METHOD}"
STAGE = "video_motion"


def measure_frame_motion(paths: Sequence[Path]) -> dict:
    """The residual over these frames, in order; a frame that cannot be decoded is skipped."""
    import cv2

    frames = []
    samples = []
    for path in paths:
        image = cv2.imread(str(path))
        if image is not None:
            frames.append(cv2.cvtColor(cv2.resize(image, (320, 240)), cv2.COLOR_BGR2GRAY))
            samples.append(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
    fact = flow_residual(frames)
    # Optional evidence beside the existing measurement. A previously measured clip
    # without this field keeps its cached answer and needs no extra playback request.
    if fixed_display(samples):
        fact["fixed_display"] = True
    return fact


def videos_owing_motion(
    store: Store, assets: Sequence[Asset], video_ids: frozenset[str]
) -> dict[str, Asset]:
    """The videos among these that no pass has measured yet in their current version, by id."""
    videos = [asset for asset in assets if asset.id in video_ids]
    digests = {video.id: source_metadata_digest(video) for video in videos}
    banked = banked_motion_residuals(store, digests, VIDEO_RESIDUAL_PRODUCER)
    return {video.id: video for video in videos if video.id not in banked}


def bank_video_motion(
    *,
    store: Store,
    videos: Mapping[str, Asset],
    frame_paths: Mapping[str, Sequence[Path]],
    progress: Callable[[str, int, int], None] | None = None,
) -> dict[str, str]:
    """Bank each video's residual over its sampled frames, with what it was measured on.

    Returns the videos whose frames could not be measured, with why. They stay unmeasured,
    which is what every video was before: their motion is still taken on what they are.
    """
    report = progress or (lambda *_args: None)
    report(STAGE, 0, len(frame_paths))
    failures: dict[str, str] = {}
    with PendingMeasurements(store) as pending:
        for index, (asset_id, paths) in enumerate(frame_paths.items(), 1):
            fact = measure_frame_motion(paths)
            if "residual" not in fact:
                failures[asset_id] = f"{fact.get('frames', 0)} of {len(paths)} frames readable"
                report(STAGE, index, len(frame_paths))
                continue
            pending.motion_residual(
                asset_id=asset_id,
                producer=VIDEO_RESIDUAL_PRODUCER,
                source_digest=source_metadata_digest(videos[asset_id]),
                measured=fact
                | {"producer": VIDEO_RESIDUAL_PRODUCER, "sampled_by": "detector_frames"},
            )
            pending.flush()
            report(STAGE, index, len(frame_paths))
    return failures
