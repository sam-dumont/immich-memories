"""Demucs 4.1 asks the Hugging Face hub for `main`; htdemucs loads a fixed revision (#3099).

Torch-free: `demucs.pretrained` is a stub, so these run in the main unit suite.
"""

from __future__ import annotations

import sys
import types

import pytest

from immich_memories.audio.generators.demucs_local import load_pretrained


@pytest.fixture
def demucs_get_model(monkeypatch):
    """Install a stub `demucs.pretrained` whose get_model the test supplies."""
    pretrained = types.ModuleType("demucs.pretrained")
    package = types.ModuleType("demucs")
    package.pretrained = pretrained
    monkeypatch.setitem(sys.modules, "demucs", package)
    monkeypatch.setitem(sys.modules, "demucs.pretrained", pretrained)

    def install(get_model):
        pretrained.get_model = get_model

    return install


def test_htdemucs_asks_the_hub_for_its_pinned_revision(monkeypatch, demucs_get_model):
    huggingface_hub = pytest.importorskip("huggingface_hub")
    calls = []

    def download(repo_id, filename, **kwargs):
        calls.append((repo_id, kwargs.get("revision")))
        return "bag"

    # Looked up at call time, as demucs.hf does.
    demucs_get_model(
        lambda name: huggingface_hub.hf_hub_download("adefossez/HTDemucs", f"{name}.yaml")
    )
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)

    assert load_pretrained("htdemucs") == "bag"
    assert calls == [("adefossez/HTDemucs", "cbc8a9b1a87023b7fd74e7b3412e6321c0eab003")]


def test_a_model_with_no_pin_loads_as_demucs_resolves_it(demucs_get_model):
    demucs_get_model(lambda name: f"loaded {name}")

    assert load_pretrained("htdemucs_ft") == "loaded htdemucs_ft"
