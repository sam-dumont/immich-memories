"""RF-DETR-Seg-nano through ONNX Runtime: every person on a photo, with their outline.

An 8-bit export of 38 MB that runs on any processor, downloaded by `models fetch`. Without the file
there is no run of one person, and everything else is as before.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from immich_memories.onnx_session import cpu_bounded_options, open_inference_session
from immich_memories.photos.body_outlines import Seen
from immich_memories.pinned_models import BODY_OUTLINES
from immich_memories.triage.encoder import provider_chain
from immich_memories.triage.preprocess import IMAGENET_MEAN, IMAGENET_STD

__all__ = ["BodyModel", "body_model_path"]

_FILE = "rf-detr-seg-nano-int8.onnx"
_SIDE = 312
_OUTPUTS = ("person", "boxes", "masks")


def body_model_path(encoder: Path) -> Path:
    """Beside the encoder, wherever an install keeps that."""
    return encoder.with_name(_FILE)


class _Session(Protocol):
    def run(self, output_names: Any, input_feed: dict[str, np.ndarray]) -> Sequence[Any]: ...


@dataclass(frozen=True)
class BodyModel:
    session: _Session
    key: str

    def seen(self, picture: np.ndarray) -> Seen:
        """The people on a BGR photo, whatever its shape: the model reads all of it as a square."""
        import cv2

        small = cv2.resize(picture, (_SIDE, _SIDE), interpolation=cv2.INTER_AREA)
        pixels = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32) / 255
        pixels = ((pixels - IMAGENET_MEAN) / IMAGENET_STD).astype(np.float32)
        batch = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])
        scores, boxes, masks = self.session.run(list(_OUTPUTS), {"pixel_values": batch})
        return scores[0], boxes[0], masks[0]

    @classmethod
    def open(cls, path: Path) -> BodyModel:
        """The pinned export, opened once per process; any other file is refused.

        On the processor, even beside a graphics card: 8-bit weights are made for it.
        """
        stat = path.stat()
        file = (str(path), stat.st_mtime_ns, stat.st_size)
        with _LOCK:
            if file not in _OPENED:
                with path.open("rb") as handle:
                    digest = hashlib.file_digest(handle, "sha256").hexdigest()
                if digest != BODY_OUTLINES.sha256:
                    raise RuntimeError("The outline model isn't the file this version knows")
                _OPENED[file] = cls(_session(path), digest[:16])
            return _OPENED[file]


_OPENED: dict[tuple[str, int, int], BodyModel] = {}
_LOCK = threading.Lock()


def _session(path: Path) -> Any:
    import onnxruntime as ort

    providers = list(provider_chain("cpu", ort.get_available_providers()))
    return open_inference_session(ort, path, options=cpu_bounded_options(ort), providers=providers)
