"""Days with a starred HLG video, for films that have to be HLG.

A film takes the HDR most of its shots have, and a photo with a gain map counts for PQ. So an HLG
film needs more of these videos than it shows of such photos.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from tests.e2e.fake_library import HELD_PICTURES, HOME, LIBRARY, Picture
from tests.integration.features.hdr_films import HLG, hlg_video


def hlg_days(first: date, apart: int, count: int = 8) -> tuple[Picture, ...]:
    """`count` starred videos of Kit, one every `apart` days."""
    # The preview Immich has of each is another photo of the library: none looks like the next.
    looks = [one for one in LIBRARY if not one.is_video and one.height > one.width][::3]
    return tuple(
        replace(
            HELD_PICTURES[0],
            asset_id=f"hlg-{number}",
            filename=f"IMG_6{number:03}.mp4",
            kind="video",
            taken_at=f"{first + timedelta(days=apart * number)}T15:00:00.000Z",
            caption=f"Kit is playing, number {number}",
            scene=f"hlg-{number}",
            source_id=looks[number].asset_id,
            place=HOME,
            is_favorite=True,
            drop_reason=None,
            people=("Kit",),
            faces=(),
            width=640,
            height=360,
            size=(640, 360),
            seconds=20.0,
        )
        for number in range(count)
    )


def as_hlg(root: Path, videos: tuple[Picture, ...], transfer: str = HLG) -> dict[str, Path]:
    """The original of each of these videos, in HLG or in PQ."""
    path = root / "hdr.mp4"
    hlg_video(path, transfer)
    return {video.asset_id: path for video in videos}
