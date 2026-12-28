"""Where a rendered still's picture is on its frames, without looking at them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from immich_memories.photos.photo_looks import CropWindow, FramedStill
from immich_memories.photos.renderer import KenBurnsParams, crop_window, photo_window
from immich_memories.processing.join_views import View

__all__ = ["StillPlace"]


@dataclass(frozen=True, slots=True)
class StillPlace:
    """A still's crop and its move, as the renderer drew them."""

    crop: CropWindow
    params: KenBurnsParams
    # Where the cropped picture stands on the frame, in shares of it.
    stands: View

    @classmethod
    def of(cls, still: FramedStill, canvas: tuple[int, int]) -> StillPlace:
        height, width = still.pixels.shape[:2]
        x, y, wide, high = photo_window((width, height), canvas)
        stands = View(x / canvas[0], y / canvas[1], wide / canvas[0], high / canvas[1])
        return cls(still.window or CropWindow(0.0, 0.0, 1.0, 1.0), still.params, stands)

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> StillPlace:
        """Back from `dataclasses.asdict` and JSON, which has lists for tuples."""
        moves: dict[str, Any] = {
            name: tuple(value) if isinstance(value, list) else value
            for name, value in record["params"].items()
        }
        crop, stands = CropWindow(**record["crop"]), View(**record["stands"])
        return cls(crop, KenBurnsParams(**moves), stands)

    def at(self, seconds: float) -> View:
        """The whole picture's view, which reaches past the frame where the still is cropped."""
        last = max(1, int(self.params.fps * self.params.duration) - 1)
        share = min(1.0, max(0.0, seconds * self.params.fps / last))
        x, y, size = crop_window(self.params, share)
        wide, high = self.stands.width / size, self.stands.height / size
        left = self.stands.left - (x - size / 2) * wide
        top = self.stands.top - (y - size / 2) * high
        whole = wide / self.crop.width, high / self.crop.height
        return View(
            left - self.crop.left * whole[0], top - self.crop.top * whole[1], whole[0], whole[1]
        )
