"""`immich-memories models fetch` against a local HTTP fixture."""

from __future__ import annotations

import hashlib
import http.server
import sys
import threading
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

import pytest
from click.testing import CliRunner, Result

from immich_memories import model_acquisition
from immich_memories.analysis.preparation.detectors import (
    DOCLING_REPO,
    DOCLING_REVISION,
)
from immich_memories.cli import main
from immich_memories.cli import models_cmd as cli_models
from immich_memories.config.loader import Config
from immich_memories.pinned_download import fetch_pinned_model


class _Fixture:
    """A throwaway HTTP server that serves one body and counts its requests."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.requests = 0
        fixture = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 — BaseHTTPRequestHandler's name
                fixture.requests += 1
                self.send_response(200)
                self.send_header("Content-Length", str(len(fixture.body)))
                self.end_headers()
                self.wfile.write(fixture.body)

            def log_message(self, *args: object) -> None:
                return

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/dinov2-small.onnx"

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


EXPORT = b"onnx-graph-bytes" * 64
EXPORT_SHA256 = hashlib.sha256(EXPORT).hexdigest()


@pytest.fixture
def served() -> Iterator[_Fixture]:
    fixture = _Fixture(EXPORT)
    try:
        yield fixture
    finally:
        fixture.close()


def test_fetch_writes_the_export_only_when_the_digest_matches(
    served: _Fixture, tmp_path: Path
) -> None:
    destination = tmp_path / "models" / "dinov2-small.onnx"

    outcome = fetch_pinned_model(url=served.url, destination=destination, sha256=EXPORT_SHA256)

    assert outcome == "downloaded"
    assert destination.read_bytes() == EXPORT


def test_a_wrong_digest_leaves_nothing_on_disk(served: _Fixture, tmp_path: Path) -> None:
    destination = tmp_path / "models" / "dinov2-small.onnx"

    with pytest.raises(ValueError, match="is not the pinned"):
        fetch_pinned_model(url=served.url, destination=destination, sha256="0" * 64)

    assert not destination.exists()
    assert list(destination.parent.iterdir()) == []


def test_an_existing_export_is_a_no_op_until_forced(served: _Fixture, tmp_path: Path) -> None:
    destination = tmp_path / "dinov2-small.onnx"
    destination.write_bytes(EXPORT)

    assert (
        fetch_pinned_model(url=served.url, destination=destination, sha256=EXPORT_SHA256)
        == "present"
    )
    assert served.requests == 0

    forced = fetch_pinned_model(
        url=served.url, destination=destination, sha256=EXPORT_SHA256, force=True
    )

    assert forced == "downloaded"
    assert served.requests == 1


def test_a_body_over_the_cap_is_refused(tmp_path: Path) -> None:
    fixture = _Fixture(b"x" * 4096)
    try:
        destination = tmp_path / "dinov2-small.onnx"
        with pytest.raises(ValueError, match="refused past"):
            fetch_pinned_model(
                url=fixture.url,
                destination=destination,
                sha256=EXPORT_SHA256,
                max_bytes=1024,
            )
    finally:
        fixture.close()

    assert not destination.exists()


@pytest.fixture(autouse=True)
def music_installs(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Record the music-v5 install instead of downloading the 200 MB library.

    WHY: the pinned archive lives on a GitHub release; its unpacking has its own tests.
    """
    calls: list[dict] = []
    monkeypatch.setattr(
        cli_models,
        "install_music_v5",
        lambda dest, **kw: calls.append({"dest": dest, **kw}) or "present",
    )
    return calls


def test_fetch_installs_music_v5_and_force_reaches_it_unless_music_is_off(
    music_installs: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: the other artifacts are not under test here and live on the network.
    monkeypatch.setattr(cli_models, "fetch_pinned_model", lambda **_: "present")
    assert _invoke(["models", "fetch", "--no-detectors", "--force"], Config()).exit_code == 0
    assert len(music_installs) == 1
    assert music_installs[0]["force"] is True

    music_installs.clear()
    quiet = Config(audio={"no_music": True})
    result = _invoke(["models", "fetch", "--no-detectors"], quiet)
    assert result.exit_code == 0
    assert music_installs == []
    assert "music" not in result.output


def _invoke(args: list[str], config: Config) -> Result:
    runner = CliRunner()
    # WHY: both boundaries reach the developer's own home directory.
    with (
        # WHY: init_config_dir writes into the real ~/.immich-memories.
        patch("immich_memories.cli.init_config_dir"),
        # WHY: get_config reads the developer's own config file.
        patch("immich_memories.cli.get_config", return_value=config),
    ):
        return runner.invoke(main, args, catch_exceptions=False)


def test_fetch_includes_default_gemma_only_when_owned_reader_is_enabled(monkeypatch):
    downloads = []

    def download(**kwargs):
        downloads.append(kwargs["url"])
        return "present"

    # WHY: do not download multi-gigabyte weights; exercise the real CLI's artifact choices.
    monkeypatch.setattr(cli_models, "fetch_pinned_model", download)
    config = Config(llm={"enabled": True})
    assert _invoke(["models", "fetch", "--no-detectors"], config).exit_code == 0
    assert sum("gemma-4-E4B-it-GGUF" in url for url in downloads) == 2
    downloads.clear()
    config.llm.enabled = False
    assert _invoke(["models", "fetch", "--no-detectors"], config).exit_code == 0
    assert not any("gemma" in url for url in downloads)


def test_fetch_preserves_a_custom_gemma_projector(tmp_path, monkeypatch):
    from immich_memories.local_inference import local_reader_paths

    projector = tmp_path / "custom.gguf"
    projector.write_bytes(b"custom projector")
    downloads = []
    # WHY: replace the network boundary, while checking actual artifact destinations.
    monkeypatch.setattr(
        cli_models, "fetch_pinned_model", lambda **kw: downloads.append(kw) or "present"
    )
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    config = Config(llm={"enabled": True, "local_mmproj": str(projector)})
    assert local_reader_paths(config.llm)[1] == projector
    assert _invoke(["models", "fetch", "--no-detectors", "--force"], config).exit_code == 0
    reader_downloads = [d for d in downloads if "gemma-4-E4B-it-GGUF" in d["url"]]
    assert len(reader_downloads) == 1
    assert all(d["destination"] != projector for d in downloads)
    assert projector.read_bytes() == b"custom projector"


def test_models_fetch_lands_the_configured_path_from_the_configured_url(
    served: _Fixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = tmp_path / "models" / "dinov2-small.onnx"
    # WHY: the pinned 88 MB export cannot live in the repo, so the fixture's own
    # digest stands in for it; everything else is the production command.
    monkeypatch.setattr(
        model_acquisition, "ENCODER", replace(model_acquisition.ENCODER, sha256=EXPORT_SHA256)
    )
    config = Config(
        triage={"encoder": str(destination), "encoder_url": served.url},
        free_text=_served_wordnet(served, tmp_path, monkeypatch),
    )

    # WHY: --no-detectors keeps this test on the encoder. Warming the detectors
    # needs huggingface-hub, which the editorial extra carries and CI does not
    # install, so the default path would exit 1 before the encoder is checked.
    result = _invoke(["models", "fetch", "--no-detectors"], config)

    assert result.exit_code == 0
    assert destination.read_bytes() == EXPORT
    assert str(destination) in result.output


def test_models_fetch_lands_the_wordnet_corpus_free_text_reads(
    served: _Fixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _pinned_everywhere(served, tmp_path, monkeypatch)

    result = _invoke(["models", "fetch", "--no-detectors"], config)

    assert result.exit_code == 0
    assert (tmp_path / "wordnet" / "wordnet.zip").read_bytes() == EXPORT
    assert "wordnet" in result.output


def test_models_fetch_refuses_an_export_that_is_not_the_pinned_one(
    served: _Fixture, tmp_path: Path
) -> None:
    destination = tmp_path / "models" / "dinov2-small.onnx"
    config = Config(triage={"encoder": str(destination), "encoder_url": served.url})

    result = _invoke(["models", "fetch"], config)

    assert result.exit_code == 1
    assert not destination.exists()
    assert "not the pinned" in result.output


def _recording_hub(calls: list[tuple[str, str, str]]) -> ModuleType:
    module = ModuleType("huggingface_hub")

    def hf_hub_download(repo_id: str, filename: str, *, revision: str, **kwargs: object) -> str:
        calls.append((repo_id, revision, filename))
        return f"/cache/{repo_id}/{filename}"

    module.hf_hub_download = hf_hub_download  # type: ignore[attr-defined]
    return module


def _pinned_everywhere(served: _Fixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    """One config whose every pinned artifact resolves to the local fixture.

    WHY: the real pins are an 88 MB encoder and a 22.5 MB detector export that
    cannot live in the repo, so the fixture's own digest stands in for both.
    """
    monkeypatch.setattr(
        model_acquisition, "ENCODER", replace(model_acquisition.ENCODER, sha256=EXPORT_SHA256)
    )
    monkeypatch.setattr(
        model_acquisition, "MARQO_ONNX", replace(model_acquisition.MARQO_ONNX, sha256=EXPORT_SHA256)
    )
    return Config(
        triage={"encoder": str(tmp_path / "dinov2.onnx"), "encoder_url": served.url},
        editorial={
            "preparation": {
                "marqo_onnx": str(tmp_path / "nsfw-marqo-384.onnx"),
                "marqo_onnx_url": served.url,
            }
        },
        free_text=_served_wordnet(served, tmp_path, monkeypatch),
    )


def _served_wordnet(
    served: _Fixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, str]:
    """The WordNet corpus from the local fixture: a fetch never reaches GitHub from a test.

    WHY: the pinned corpus is 11 MB, so the fixture's own digest stands in for it.
    """
    monkeypatch.setattr(
        model_acquisition, "WORDNET", replace(model_acquisition.WORDNET, sha256=EXPORT_SHA256)
    )
    return {"wordnet": str(tmp_path / "wordnet" / "wordnet.zip"), "wordnet_url": served.url}


def test_models_fetch_lands_every_artifact_a_first_run_needs(
    served: _Fixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str, str]] = []
    # WHY: hf_hub_download reaches Hugging Face, and huggingface-hub is an
    # `editorial`-extra dependency the unit environment does not install.
    monkeypatch.setitem(sys.modules, "huggingface_hub", _recording_hub(calls))
    config = _pinned_everywhere(served, tmp_path, monkeypatch)

    result = _invoke(["models", "fetch", "--detectors"], config)

    assert result.exit_code == 0
    assert (tmp_path / "dinov2.onnx").read_bytes() == EXPORT
    assert (tmp_path / "nsfw-marqo-384.onnx").read_bytes() == EXPORT
    assert calls == [(DOCLING_REPO, DOCLING_REVISION, "model.onnx")]


def test_models_fetch_refuses_a_detector_export_that_is_not_the_pinned_one(
    served: _Fixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        model_acquisition, "ENCODER", replace(model_acquisition.ENCODER, sha256=EXPORT_SHA256)
    )
    config = Config(
        triage={"encoder": str(tmp_path / "dinov2.onnx"), "encoder_url": served.url},
        editorial={
            "preparation": {
                "marqo_onnx": str(tmp_path / "nsfw-marqo-384.onnx"),
                "marqo_onnx_url": served.url,
            }
        },
        free_text=_served_wordnet(served, tmp_path, monkeypatch),
    )

    result = _invoke(["models", "fetch", "--detectors"], config)

    assert result.exit_code == 1
    assert not (tmp_path / "nsfw-marqo-384.onnx").exists()
    assert "nsfw_marqo" in result.output
    assert "not the pinned" in result.output


def test_no_detectors_leaves_the_detector_artifacts_alone(
    served: _Fixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str, str]] = []
    # WHY: the same two boundaries as above — the Hub and the optional extra.
    monkeypatch.setitem(sys.modules, "huggingface_hub", _recording_hub(calls))
    config = _pinned_everywhere(served, tmp_path, monkeypatch)

    result = _invoke(["models", "fetch", "--no-detectors"], config)

    assert result.exit_code == 0
    assert calls == []
    assert not (tmp_path / "nsfw-marqo-384.onnx").exists()


def test_nas_default_fetch_omits_detector_downloads(served, tmp_path, monkeypatch):
    config = _pinned_everywhere(served, tmp_path, monkeypatch)
    assert config.tier == "basic"
    result = _invoke(["models", "fetch"], config)
    assert result.exit_code == 0
    assert (tmp_path / "dinov2.onnx").exists()
    assert not (tmp_path / "nsfw-marqo-384.onnx").exists()


def test_failed_signed_mirror_download_does_not_print_url_credentials(served, tmp_path):
    config = Config(
        tier="basic",
        triage={
            "encoder": str(tmp_path / "encoder.onnx"),
            "encoder_url": served.url + "?token=private-signed-mirror-token",
        },
        free_text={"wordnet": str(tmp_path / "wordnet.zip")},
    )

    result = _invoke(["models", "fetch"], config)

    assert result.exit_code == 1
    assert "is not the pinned" in result.output
    assert "private-signed-mirror-token" not in result.output


@pytest.mark.parametrize("tier", ["basic", "gpu"])
def test_fetch_names_the_tier_before_the_first_download(served, tmp_path, monkeypatch, tier):
    config = _pinned_everywhere(served, tmp_path, monkeypatch)
    config.tier = tier

    result = _invoke(["models", "fetch", "--no-detectors"], config)

    assert result.exit_code == 0
    assert result.output.splitlines()[0] == f"models: tier {tier}"


def test_a_download_refused_every_time_fails_and_says_what_to_do(tmp_path, monkeypatch):
    class Refusing(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 — BaseHTTPRequestHandler's name
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return

    # WHY: skip the real waits between tries; the refusals and the retries stay real.
    monkeypatch.setattr("immich_memories.pinned_download.time.sleep", lambda _seconds: None)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Refusing)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        config_path = tmp_path / "config.yaml"
        config_path.write_text(
            "immich:\n  url: http://immich\n  api_key: key\n"
            "triage:\n"
            f"  encoder: {tmp_path / 'encoder.onnx'}\n"
            f"  encoder_url: http://127.0.0.1:{server.server_port}/encoder.onnx\n"
        )
        result = CliRunner().invoke(main, ["-c", str(config_path), "models", "fetch"])
    finally:
        server.shutdown()
        server.server_close()

    assert result.exit_code == 1
    assert "encoder: HTTP Error 403" in result.output
    assert "6 tries" in result.output
    assert "run the command again later" in result.output
    assert not (tmp_path / "encoder.onnx").exists()
