"""Each log line is said once per process, and only when it is true (#3066)."""

from __future__ import annotations

import io
import logging
import warnings
from pathlib import Path
from unittest.mock import MagicMock, patch

import yaml

from immich_memories import logging_config
from immich_memories.cli._generate_display import print_generation_result
from immich_memories.cli._helpers import quiet_output
from immich_memories.config.loader import Config
from immich_memories.processing.assembly_config import AssemblyClip, AssemblySettings
from immich_memories.processing.assembly_engine import create_assembly_context
from immich_memories.processing.encoding_plan import EncodingPlan, HdrTransfer, OutputCodec


def test_removed_key_warning_is_said_once_across_loads(tmp_path: Path, caplog) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"advanced": {"analysis": {"max_refinement_passes": 3}}}))

    with caplog.at_level(logging.WARNING):
        Config.from_yaml(path)
        Config.from_yaml(path)

    said = [r for r in caplog.records if "max_refinement_passes" in r.getMessage()]
    assert len(said) == 1


def test_wildcard_host_warning_is_said_once_across_loads(tmp_path: Path, caplog) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"server": {"host": "0.0.0.0"}}))  # noqa: S104

    with caplog.at_level(logging.WARNING):
        Config.from_yaml(path)
        Config.from_yaml(path)

    assert len([r for r in caplog.records if "server.host" in r.getMessage()]) == 1


def _mixed_hdr_calls(announce: bool | None) -> None:
    plan = EncodingPlan(
        codec=OutputCodec.H264,
        encoder="libx264",
        encoder_args=("-preset", "medium", "-crf", "18"),
        target_transfer=HdrTransfer.NONE,
        tone_map_to_sdr=False,
        pixel_format="yuv420p",
        container="mp4",
    )
    settings = AssemblySettings(encoding_plan=plan)
    prober = MagicMock()
    prober.detect_max_framerate.return_value = 30
    clips = [AssemblyClip(path=Path("a.mp4"), duration=5.0)]
    extra = {} if announce is None else {"announce_mixed_hdr": announce}
    # WHY: the real probe needs ffprobe on a real file.
    with patch(
        "immich_memories.processing.assembly_engine.get_clip_hdr_types",
        return_value=["hlg", "pq"],
    ):
        create_assembly_context(settings, prober, clips, 1920, 1080, **extra)


def test_mixed_hdr_is_said_by_the_film_and_not_by_title_contexts(caplog) -> None:
    with caplog.at_level(logging.WARNING):
        _mixed_hdr_calls(None)
        _mixed_hdr_calls(False)
        _mixed_hdr_calls(False)

    assert len([r for r in caplog.records if "Mixed HDR" in r.getMessage()]) == 1


def test_an_uploaded_and_removed_film_is_not_reported_as_saved(tmp_path: Path, caplog) -> None:
    gone = tmp_path / "film.mp4"  # never written: the upload removed it
    with quiet_output(True), caplog.at_level(logging.INFO):
        print_generation_result(
            dry_run=False,
            no_render=False,
            result_path=gone,
            should_upload=True,
            album_name="Trips",
        )

    out = "\n".join(r.getMessage() for r in caplog.records)
    assert "Video saved to" not in out
    assert "Uploaded to Immich" in out
    assert "removed" in out


def test_library_warnings_go_through_logging() -> None:
    stream = io.StringIO()
    # WHY: other tests may have left captureWarnings on while pytest restored showwarning,
    # which makes the next captureWarnings(True) a no-op; start from a known state.
    logging.captureWarnings(False)
    logging_config.configure_logging(fmt="text", level="INFO", stream=stream)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("always")
            warnings.warn("temperature clamped", RuntimeWarning, stacklevel=1)
        assert "temperature clamped" in stream.getvalue()
    finally:
        logging.captureWarnings(False)


def test_store_revision_line_is_said_once_across_settings_reads(
    tmp_path: Path, caplog, monkeypatch
) -> None:
    from immich_memories.config import unsupported
    from immich_memories.db.migrate import downgrade
    from immich_memories.db.store import StoreLocation, close_stores, open_store
    from immich_memories.settings_store import SettingsStore, read_settings

    location = StoreLocation(url=f"sqlite:///{tmp_path / 'store.db'}")
    store = open_store(location=location)
    SettingsStore(store, None).save({"output.resolution": "720p"})
    downgrade(store, "0010_run_film_timeline")
    close_stores()
    monkeypatch.setenv("IMMICH_MEMORIES_DATABASE_URL", location.url)
    config = Config()
    with unsupported.every_warning_said_again(), caplog.at_level(logging.INFO):
        for _ in range(2):
            with read_settings(config):
                pass

    assert len([r for r in caplog.records if "app expects" in r.getMessage()]) == 1
