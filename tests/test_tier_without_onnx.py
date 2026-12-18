"""An Intel Mac, which cannot install the `editorial` extra, prepares on metadata, not on models."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest

from immich_memories.config.loader import Config


def _without_onnx(**settings) -> Config:
    # WHY: the missing runtime is the input; tier resolution itself runs for real.
    with patch("immich_memories.config.tiers.onnx_runtime_available", return_value=False):
        return Config(**settings)


@pytest.mark.parametrize("tier", ["basic", "gpu"])
def test_no_onnx_runtime_prepares_on_metadata_only(tier: str) -> None:
    config = _without_onnx(tier=tier)

    assert config.editorial.preparation.tier == "metadata_only"
    assert not config.editorial.preparation.demands_models
    assert config.editorial.detectors_enabled is False
    assert config.editorial.laya_audience is False


def test_no_onnx_runtime_says_why_once(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from immich_memories.config import tiers

    monkeypatch.setattr(tiers, "_said_without_onnx", [False])
    with caplog.at_level(logging.WARNING, logger="immich_memories.config.tiers"):
        _without_onnx(tier="basic")
        _without_onnx(tier="basic")

    said = [r for r in caplog.records if "ONNX Runtime has no build here" in r.getMessage()]
    assert len(said) == 1
    assert "metadata only" in said[0].getMessage() and "Docker" in said[0].getMessage()


def test_an_install_with_onnx_runtime_keeps_its_tier() -> None:
    # WHY: pin the platform answer so the test holds on an Intel Mac runner too.
    with patch("immich_memories.config.tiers.onnx_runtime_available", return_value=True):
        config = Config(tier="basic")

    assert config.editorial.preparation.tier == "no_captions"


@pytest.mark.parametrize(
    ("system", "machine", "available"),
    [("darwin", "x86_64", False), ("darwin", "arm64", True), ("linux", "x86_64", True)],
)
def test_onnx_runtime_is_missing_only_on_an_intel_mac(system, machine, available) -> None:
    from immich_memories.config import tiers

    # WHY: the host's platform is the input under test.
    with (
        patch.object(tiers.sys, "platform", system),
        patch.object(tiers.platform, "machine", return_value=machine),
    ):
        assert tiers.onnx_runtime_available() is available
