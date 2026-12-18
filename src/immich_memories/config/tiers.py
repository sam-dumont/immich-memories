"""The three product tiers: CPU classifiers, light GPU models, and an added prose LLM.

`tier: auto` resolves inference capability and the configured LLM, then sets one contract
for preparation and selection. Only ``full`` uses an LLM for selection:

* ``basic``: inexpensive CPU heads and rules, no Marqo/Docling, captions or Laya.
* ``gpu``: every light model. The caption server, the heads and detectors, and Laya for the
  sharing question. Selection still uses the rules reader.
* ``full``: the ``gpu`` tier plus an LLM for prose and polish. It refuses to load without the
  LLM enabled with a nonblank ``model``; named providers fill their hosted URL,
  otherwise a blank ``base_url`` runs locally.

Configured text features (titles and music mood) work on every tier. The sharing question
never goes to an LLM on any tier.
"""

from __future__ import annotations

import logging
import platform
import sys
from typing import TYPE_CHECKING, Any, Literal

from immich_memories.analysis.captions.identity import llm_caption_identity
from immich_memories.config.compute import inference_acceleration
from immich_memories.config.models.editorial_preparation import LLM_CAPTION_WARNING

if TYPE_CHECKING:
    from immich_memories.config.loader import Config

logger = logging.getLogger(__name__)

ProductTier = Literal["basic", "gpu", "full"]
TierSetting = Literal["auto", ProductTier]

# (section path, field) -> value, per tier. The section path is walked from the Config.
_READER = ("editorial",), "reader"
_PREPARATION = ("editorial", "preparation"), "tier"
_LAYA = ("editorial",), "laya_audience"
_DETECTORS = ("editorial",), "detectors_enabled"

TIERS: dict[str, dict[tuple[tuple[str, ...], str], Any]] = {
    "basic": {_READER: "rules", _PREPARATION: "no_captions", _LAYA: False, _DETECTORS: False},
    "gpu": {_READER: "rules", _PREPARATION: "full", _LAYA: True, _DETECTORS: True},
    "full": {_READER: "model", _PREPARATION: "full", _LAYA: True, _DETECTORS: True},
}


def nas_draft_config(config: Config) -> Config:
    """Keep the film's detector policies while making its first pass without captions or Laya."""
    draft = config.model_copy(deep=True)
    draft.tier = "basic"
    draft.editorial.reader = "rules"
    draft.editorial.laya_audience = False
    draft.editorial.preparation.caption_provider = "smolvlm"
    if draft.editorial.preparation.demands_captions:
        draft.editorial.preparation.tier = "no_captions"
    return draft


def _section(config: Config, path: tuple[str, ...]) -> Any:
    section: Any = config
    for name in path:
        section = getattr(section, name)
    return section


_last_resolution: list[tuple[str, str] | None] = [None]


def _say_auto_resolution(tier: str, reason: str) -> None:
    # The config loads several times per command; say each answer once per process.
    if (tier, reason) == _last_resolution[0]:
        return
    _last_resolution[0] = (tier, reason)
    logger.info(
        "Tier auto resolved to %s on this machine. %s. "
        "A container without the GPU resolves its own; pin the install with tier: gpu or full",
        tier,
        reason,
    )


def apply_tier(config: Config) -> dict[str, Any]:
    """Resolve one product tier and apply its preparation and reader contract."""
    applied = _apply_caption_provider(config)
    if config.tier == "auto":
        accelerated, reason = inference_acceleration(config.inference)
        config.tier = "basic"
        if accelerated:
            config.tier = "full" if _llm_configured(config) else "gpu"
        applied["tier"] = config.tier
        _say_auto_resolution(config.tier, reason)
    if config.tier == "full":
        _require_llm_endpoint(config)
    elif config.llm.enabled and config.llm.model.strip():
        logger.warning(
            "The configured LLM can supply titles and music mood; selection stays on %s. "
            "Model refinement requires GPU capability and the full tier's caption and Laya services.",
            config.tier,
        )
    # A source that set one of these keys was already named by `warn_unsupported_keys`.
    contract = TIERS[config.tier]
    if not onnx_runtime_available():
        contract = contract | _WITHOUT_ONNX
        _say_without_onnx()
    for (path, field), value in contract.items():
        section = _section(config, path)
        setattr(section, field, value)
        applied[".".join((*path, field))] = value
    return applied


# ONNX Runtime publishes no Intel Mac build the app can use, so an Intel Mac installs
# without the `editorial` extra: the encoder, heads, detectors and Laya cannot open there,
# and preparation reads metadata only. Decided by the platform, not by probing the
# import: the unit suite runs without the extra on purpose (`make dev-test`).
_WITHOUT_ONNX: dict[tuple[tuple[str, ...], str], Any] = {
    _PREPARATION: "metadata_only",
    _LAYA: False,
    _DETECTORS: False,
}
_said_without_onnx: list[bool] = [False]


def onnx_runtime_available() -> bool:
    """False on an Intel Mac (or an x86_64 Python under Rosetta), where it has no build."""
    return not (sys.platform == "darwin" and platform.machine() == "x86_64")


def _say_without_onnx() -> None:
    if _said_without_onnx[0]:
        return
    _said_without_onnx[0] = True
    logger.warning(
        "Intel Mac: ONNX Runtime has no build here, so pictures are prepared on metadata "
        "only: no picture checks, detectors or family-viewing pre-screen, and every picture "
        "is held to family viewing. The Docker image runs every feature"
    )


def _apply_caption_provider(config: Config) -> dict[str, Any]:
    if config.editorial.preparation.caption_provider != "llm":
        return {}
    if not _llm_configured(config):
        raise ValueError("caption_provider: llm needs an enabled LLM and model")
    logger.warning(LLM_CAPTION_WARNING)
    config.editorial.description_model = llm_caption_identity(
        config.llm, config.editorial.preparation.caption_artifact_id
    )
    return {"editorial.description_model": config.editorial.description_model}


def _llm_configured(config: Config) -> bool:
    llm = config.llm
    return bool(llm.enabled and llm.model.strip())


def _require_llm_endpoint(config: Config) -> None:
    if not _llm_configured(config):
        raise ValueError(
            "tier: full needs an enabled LLM: set advanced.llm.enabled: true and choose "
            "a model. A blank base_url runs locally; a URL uses that server. "
            "Choose tier: gpu for every light model and no LLM"
        )
