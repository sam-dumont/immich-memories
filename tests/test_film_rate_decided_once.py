"""A film plays at the one frame rate its videos decided before it was put together."""

from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path

from immich_memories.generate import GenerationParams, generate_memory
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.ffmpeg_prober import film_frame_rate
from immich_memories.processing.probe_cache import ProbeCache
from tests.conftest import make_clip
from tests.web_api_fixtures import config_in

# Most of its seconds are fast footage, until the ending takes a second of the last video.
_FILM = (("slow", 30, 3.0), ("fast", 60, 3.5))


def _video(path: Path, fps: int, seconds: float) -> Path:
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i"]
    command += [f"testsrc=s=320x180:r={fps}:d={seconds}", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(command, check=True)  # noqa: S603
    return path


def test_a_film_on_the_edge_plays_at_the_rate_it_was_prepared_for(tmp_path, monkeypatch):
    prepared = [
        AssemblyClip(_video(tmp_path / f"{name}.mp4", fps, seconds), seconds, asset_id=name)
        for name, fps, seconds in _FILM
    ]
    probes = ProbeCache()
    before = film_frame_rate(prepared, lambda path: probes.get(path).fps)

    # WHY: preparing a source downloads it from Immich; all after that is the real render.
    monkeypatch.setattr(
        "immich_memories.generate_render.extract_clips", lambda *_args, **_kwargs: prepared
    )
    film = generate_memory(
        GenerationParams(
            clips=[make_clip(name, width=320, height=180, duration=s) for name, _, s in _FILM],
            output_path=tmp_path / "out" / "film.mp4",
            config=config_in(tmp_path),
            no_music=True,
            transition="cut",
            title="One year",
            date_start=date(2024, 1, 1),
            date_end=date(2024, 12, 31),
        )
    )

    assert before == 60
    assert round(ProbeCache().get(film).fps) == before
