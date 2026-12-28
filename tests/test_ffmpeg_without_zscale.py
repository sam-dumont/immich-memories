"""An FFmpeg that can't convert HDR is named before a film is drawn, with what to install."""

from __future__ import annotations

from pathlib import Path

import pytest

from immich_memories import generate_clips
from immich_memories.api.models import AssetType
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_settings import warn_of_hdr_without_zscale
from immich_memories.preflight import CheckStatus
from immich_memories.preflight_ffmpeg import check_ffmpeg
from immich_memories.processing import hdr_utilities
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.probe_cache import ProbeCache
from tests.conftest import make_clip

_HDR = Path(__file__).parent / "fixtures/hdr_samples/dolby_vision_84.mov"


@pytest.fixture
def zscale(monkeypatch):
    # WHY: which filters FFmpeg was built with is outside the app.
    return lambda there: monkeypatch.setattr(hdr_utilities, "_zscale_cache", there)


@pytest.fixture
def system(monkeypatch):
    # WHY: what to install depends on the machine the app runs on.
    return lambda name: monkeypatch.setattr("platform.system", lambda: name)


def test_preflight_says_what_does_not_work_and_what_to_install_on_a_mac(zscale, system):
    zscale(False)
    system("Darwin")

    row = check_ffmpeg()

    assert row.status is CheckStatus.WARNING
    assert "HDR" in row.message
    assert "brew install ffmpeg-full" in row.details
    assert "PATH" in row.details


def test_elsewhere_preflight_names_no_mac_package(zscale, system):
    zscale(False)
    system("Linux")

    row = check_ffmpeg()

    assert row.status is CheckStatus.WARNING
    assert "brew" not in row.details
    assert "libzimg" in row.details


def test_preflight_is_content_with_an_ffmpeg_that_has_the_filter(zscale):
    zscale(True)

    assert check_ffmpeg().status is CheckStatus.OK


def test_preflight_tells_a_missing_ffmpeg_from_one_without_the_filter(monkeypatch, zscale):
    zscale(False)
    monkeypatch.setattr("shutil.which", lambda _name: None)

    row = check_ffmpeg()

    assert row.status is CheckStatus.WARNING
    assert "PATH" in row.message
    assert "HDR" not in row.message


def _video(path: Path, name: str) -> AssemblyClip:
    return AssemblyClip(path=path, duration=1.0, asset_id=name)


def test_a_film_with_an_hdr_video_warns_once_and_goes_on(zscale, system, caplog):
    zscale(False)
    system("Darwin")

    warn_of_hdr_without_zscale([_video(_HDR, "one"), _video(_HDR, "two")], ProbeCache())

    [said] = [record for record in caplog.records if record.levelname == "WARNING"]
    assert "2 HDR videos" in said.getMessage()
    assert "brew install ffmpeg-full" in said.getMessage()


def test_a_film_without_hdr_says_nothing(zscale, caplog, tmp_path, monkeypatch):
    zscale(False)
    # WHY: ffprobe is the external boundary; the transfer it reports is the input.
    monkeypatch.setattr("immich_memories.generate_settings.detect_hdr_type", lambda *_a, **_k: None)

    warn_of_hdr_without_zscale([_video(tmp_path / "plain.mp4", "plain")], ProbeCache())

    assert not caplog.records


def test_with_the_filter_no_video_is_even_looked_at(zscale, caplog, tmp_path):
    zscale(True)

    warn_of_hdr_without_zscale([_video(tmp_path / "missing.mp4", "missing")], ProbeCache())

    assert not caplog.records


def test_the_error_that_stops_the_film_says_what_to_install(zscale, system):
    zscale(False)
    system("Darwin")

    with pytest.raises(hdr_utilities.RequiredColorConversionUnavailable, match="ffmpeg-full"):
        hdr_utilities.get_hdr_conversion_filter("hlg", "sdr", required=True)


@pytest.mark.parametrize("with_a_still", [True, False])
def test_a_run_warns_once_its_videos_are_there_and_before_it_draws_a_still(
    zscale, tmp_path, monkeypatch, caplog, with_a_still
):
    zscale(False)
    still = make_clip("still")
    still.asset.type = AssetType.IMAGE
    clips = [still, make_clip("video")] if with_a_still else [make_clip("video")]
    said_before: dict[str, int] = {}

    def rendered(_extraction, clip, _progress, _name, **_kwargs):
        said_before[clip.asset.id] = caplog.text.count("1 HDR video,")
        is_photo = clip.asset.type == AssetType.IMAGE
        return AssemblyClip(path=_HDR, duration=1.0, asset_id=clip.asset.id, is_photo=is_photo)

    # WHY: preparing a source downloads and encodes it; when the warning comes is under test.
    monkeypatch.setattr(generate_clips, "_rendered_clip", rendered)
    params = GenerationParams(clips=clips, output_path=tmp_path / "film.mp4", config=Config())

    generate_clips.extract_clips(params, None, tmp_path, scratch_dir=tmp_path)

    assert said_before == ({"video": 0, "still": 1} if with_a_still else {"video": 0})
    assert caplog.text.count("1 HDR video,") == 1
