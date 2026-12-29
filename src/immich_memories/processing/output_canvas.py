"""Resolve the single pixel canvas used by one generation run."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol, TypeVar

from immich_memories.processing.screen_fill import FilmLook, ScreenShot, filling_orientation

if TYPE_CHECKING:
    from immich_memories.config import Config

logger = logging.getLogger(__name__)

Orientation = Literal["landscape", "portrait", "square"]

_T = TypeVar("_T")

_LANDSCAPE_RESOLUTIONS: dict[str, tuple[int, int]] = {
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "4k": (3840, 2160),
}


class _SizedClip(Protocol):
    """The metadata needed to resolve a canvas without probing media files."""

    @property
    def width(self) -> int: ...

    @property
    def height(self) -> int: ...


@dataclass(frozen=True, slots=True)
class OutputCanvas:
    """One immutable output canvas shared by every rendering phase."""

    width: int
    height: int
    orientation: Orientation


def counted_orientation(clips: Sequence[_SizedClip], fallback: Orientation) -> Orientation:
    """The orientation most of ``clips`` have, a tie keeping ``fallback``.

    How a saved cut that recorded no orientation was made; every other automatic
    orientation is the one its pictures fill more of (`screen_fill`).
    """
    portrait = sum(1 for clip in clips if clip.height > clip.width)
    landscape = sum(1 for clip in clips if clip.width >= clip.height)
    if portrait > landscape:
        return "portrait"
    if landscape > portrait:
        return "landscape"
    return fallback


def _tier_for_dimensions(width: int, height: int) -> str:
    max_dimension = max(width, height)
    if max_dimension >= 2160:
        return "4k"
    if max_dimension >= 1080:
        return "1080p"
    return "720p"


def _auto_tier(clips: Sequence[_SizedClip], configured_resolution: tuple[int, int]) -> str:
    tiers = [
        _tier_for_dimensions(clip.width, clip.height)
        for clip in clips
        if clip.width > 0 and clip.height > 0
    ]
    if not tiers:
        return _tier_for_dimensions(*configured_resolution)

    for tier in ("4k", "1080p", "720p"):
        if tiers.count(tier) > len(tiers) / 2:
            return tier
    for tier in ("4k", "1080p", "720p"):
        if tier in tiers:
            return tier
    return "720p"


def oriented(width: int, height: int, orientation: Orientation) -> OutputCanvas:
    """A canvas with these edges, turned ``orientation``; a square takes the short one."""
    long_edge = max(width, height)
    short_edge = min(width, height)
    if orientation == "portrait":
        return OutputCanvas(short_edge, long_edge, orientation)
    if orientation == "square":
        return OutputCanvas(short_edge, short_edge, orientation)
    return OutputCanvas(long_edge, short_edge, orientation)


def turned_to(
    canvas: tuple[int, int], shots: Sequence[ScreenShot], look: FilmLook, fallback: Orientation
) -> tuple[int, int]:
    """``canvas`` turned the way ``shots`` fill more of it, a tie keeping ``fallback``:
    the orientation an automatic one resolves to once the cut is known."""
    turned = oriented(*canvas, filling_orientation(shots, canvas, look, fallback))
    return turned.width, turned.height


def orientation_of(canvas: tuple[int, int]) -> Orientation:
    """Which way a canvas of this size is turned."""
    width, height = canvas
    if width == height:
        return "square"
    return "landscape" if width > height else "portrait"


def capped_for(tier: str, canvas: OutputCanvas) -> OutputCanvas:
    """The canvas this product tier renders: basic stops at 1080p.

    A cut is planned for this one too, or a film drawn in full HD would go without the
    effects that are too much in 4K.
    """
    if tier != "basic" or (
        max(canvas.width, canvas.height) <= 1920 and min(canvas.width, canvas.height) <= 1080
    ):
        return canvas
    logger.info("Basic tier renders at most 1080p; capping the shared output canvas")
    return oriented(1920, 1080, canvas.orientation)


def _memory_bounded(tier: str, hardware_hevc: Callable[[], bool], *, explicit: bool) -> str:
    """Drop an automatic 4K below the floor; keep an explicit one, but say it may not fit."""
    from immich_memories.processing.memory_budget import (
        explicit_4k_warning,
        film_tier,
        floor_sentence,
        memory_budget,
    )

    budget = memory_budget()
    if (
        budget is None
        or film_tier(tier, memory=budget.size, hardware_hevc=False, explicit=False) == tier
    ):
        return tier
    # Only a box below the floor pays for probing its encoders.
    if hardware_hevc():
        return tier
    if explicit:
        logger.warning(explicit_4k_warning(budget.size))
        return tier
    logger.info(floor_sentence(budget.size))
    return film_tier(tier, memory=budget.size, hardware_hevc=False, explicit=False)


def hardware_hevc_available(config: Config) -> bool:
    """Whether this machine encodes HEVC in hardware under ``config``."""
    if not config.hardware.enabled:
        return False
    from immich_memories.processing.hardware import detect_hardware_acceleration

    return detect_hardware_acceleration(config.hardware.backend).supports_h265_encode


def _clip_id(clip: object) -> str | None:
    asset_id = getattr(clip, "asset_id", None)
    if asset_id is None:
        asset_id = getattr(getattr(clip, "asset", None), "id", None)
    return asset_id


def voting_clips(clips: Sequence[_T], selections: Sequence[object]) -> list[_T]:
    """The clips whose shape decides an automatic orientation: every one but a shared
    slot's partner, which joins the cut after it is chosen and never turns its canvas."""
    partners = {
        getattr(pick, "asset_id", None) for pick in selections if getattr(pick, "partner_of", None)
    }
    if not partners:
        return list(clips)
    return [clip for clip in clips if _clip_id(clip) not in partners]


def resolve_output_canvas(
    *,
    resolution: str | None,
    orientation: str | None,
    configured_resolution: tuple[int, int],
    clips: Sequence[_SizedClip],
    hardware_hevc: Callable[[], bool] = lambda: True,
    shots: Sequence[ScreenShot] | None = None,
    look: FilmLook = FilmLook(),
) -> OutputCanvas:
    """Resolve resolution tier and orientation once from metadata.

    Explicit command values are authoritative. ``resolution="auto"`` chooses
    the source tier, while an omitted orientation is the one in which ``shots``
    fill more of the screen under ``look`` (`screen_fill`), the configured one on a
    tie. Without ``shots``, a pool not cut yet, every clip counts alike. An automatic
    4K drops to 1080p when ``hardware_hevc()`` is false and the memory budget is
    below what a 4K software HEVC film needs.
    """
    configured_orientation: Orientation = (
        "portrait" if configured_resolution[1] > configured_resolution[0] else "landscape"
    )
    if resolution == "auto":
        tier = _memory_bounded(
            _auto_tier(clips, configured_resolution), hardware_hevc, explicit=False
        )
        width, height = _LANDSCAPE_RESOLUTIONS[tier]
    else:
        width, height = _LANDSCAPE_RESOLUTIONS.get(resolution or "", configured_resolution)
        _memory_bounded(_tier_for_dimensions(width, height), hardware_hevc, explicit=True)

    effective_orientation: Orientation
    if orientation in {"landscape", "portrait", "square"}:
        effective_orientation = orientation  # type: ignore[assignment]
    else:
        if shots is None:
            shots = [ScreenShot(clip.width or 0, clip.height or 0) for clip in clips]
        effective_orientation = filling_orientation(
            shots, (width, height), look, configured_orientation
        )
    return oriented(width, height, effective_orientation)
