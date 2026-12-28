"""The digest-pinned model artifacts an install downloads.

One table, read from both sides: `immich-memories models fetch` prepares a
laptop from it, and the inference service seeds a cold cache volume from it. A
second copy of the URLs or the digests is how a service starts banking facts the
app cannot reproduce, so there is one.
"""

from __future__ import annotations

from dataclasses import dataclass

from immich_memories.analysis.preparation.detectors import MARQO_ONNX_SHA256
from immich_memories.config.models.editorial_preparation import MARQO_ONNX_URL
from immich_memories.config.models.free_text import WORDNET_URL
from immich_memories.config.models.triage import DINOV2_SMALL_ONNX_URL
from immich_memories.free_text.lexicon import WORDNET_SHA256
from immich_memories.laya_checkpoints import LAYA_MLX_URL, LAYA_ONNX_URL
from immich_memories.triage.encoder import DINOV2_SMALL_ONNX_SHA256


@dataclass(frozen=True)
class PinnedModel:
    """One artifact: what to call it, where it comes from, and what it must hash to."""

    label: str
    url: str
    sha256: str


ENCODER = PinnedModel(
    "the pinned DINOv2 ONNX export", DINOV2_SMALL_ONNX_URL, DINOV2_SMALL_ONNX_SHA256
)
MARQO_ONNX = PinnedModel("the pinned Marqo ONNX export", MARQO_ONNX_URL, MARQO_ONNX_SHA256)
WORDNET = PinnedModel("the pinned WordNet 3.0 corpus", WORDNET_URL, WORDNET_SHA256)
# Two exports of the Apache-2.0 audience checkpoint, fetched by gpu/full or --laya.
LAYA_AUDIENCE = PinnedModel(
    "the pinned Laya audience checkpoint",
    LAYA_MLX_URL,
    "a79ad9fa3e4b5ae23e6b7ca9233f2bed50746a72baf0c3803dbecd68a6625dc4",
)
LAYA_AUDIENCE_ONNX = PinnedModel(
    "the pinned Laya audience ONNX checkpoint",
    LAYA_ONNX_URL,
    "90420ef38a5af3184bfbf9c3d5cdd030f1acac91d6dd911942d11b36e6c07c1a",
)
LAYA_MAX_BYTES = 1024 * 1024 * 1024

# RF-DETR-Seg-nano in 8 bits, for a run of one person through time: a film does without it.
BODY_OUTLINES = PinnedModel(
    "the outline model for one person through time (optional)",
    "https://github.com/sam-dumont/immich-memories/releases/download/models-v3/"
    "rf-detr-seg-nano-int8-14b12b6f.onnx",
    "14b12b6f81fe5fdc062e0edd0ad3e2fb026e0b1e6281368c65356bee2c17c73d",
)

# The generated music library: a plain tar of Opus tracks, one folder per mood. Unpacked by
# `music_library.install_music_v5` (digest check, path-traversal refusal, atomic install).
MUSIC_V5 = PinnedModel(
    "the pinned music-v5 library",
    "https://github.com/sam-dumont/immich-memories/releases/download/music-v5/"
    "immich-memories-music-v5-a2229eb9.tar",
    "a2229eb9963a7c74180f27a28acd557f0ea99eb512d9427ed9afe1dea7a69c7d",
)
MUSIC_V5_MAX_BYTES = 256 * 1024 * 1024
# The library before it: no longer fetched, still played where it is installed and v5 is not.
MUSIC_V4_SHA256 = "b22ec4e74919f37bcd7988704c48c86336d50e5c26135d5b06d3731a8f268054"

_CAPTION_BASE = (
    "https://huggingface.co/ggml-org/SmolVLM2-500M-Video-Instruct-GGUF/resolve/"
    "ccd7aae53bcb1997355c2f094959e72b3642ce17/"
)
CAPTION_MODEL = PinnedModel(
    "SmolVLM2-500M caption model (Q8)",
    _CAPTION_BASE + "SmolVLM2-500M-Video-Instruct-Q8_0.gguf",
    "6f67b8036b2469fcd71728702720c6b51aebd759b78137a8120733b4d66438bc",
)
CAPTION_PROJECTOR = PinnedModel(
    "SmolVLM2-500M image projector (Q8)",
    _CAPTION_BASE + "mmproj-SmolVLM2-500M-Video-Instruct-Q8_0.gguf",
    "921dc7e259f308e5b027111fa185efcbf33db13f6e35749ddf7f5cdb60ef520b",
)

_READER_BASE = (
    "https://huggingface.co/ggml-org/gemma-4-E4B-it-GGUF/resolve/"
    "b8093469224f83f5c38f691eb906c380e9e63114/"
)
READER_MODEL = PinnedModel(
    "Gemma 4 E4B reader (Q4)",
    _READER_BASE + "gemma-4-E4B-it-Q4_0.gguf",
    "a555b900214b477d8880e7832e0b8925e139b0159640036b09fe472b6f2097f2",
)
READER_PROJECTOR = PinnedModel(
    "Gemma 4 E4B image projector (Q8)",
    _READER_BASE + "mmproj-gemma-4-E4B-it-Q8_0.gguf",
    "197f49a93027f9843772bd24a6a9e0be2a32a788de5a3def330e9c585d86edd1",
)
READER_MAX_BYTES = 5 * 1024**3
