"""Source preparation overlaps slow inputs without reordering the final film."""

import hashlib
import subprocess
from contextlib import contextmanager
from pathlib import Path
from threading import Event, get_ident

import pytest

from immich_memories.cache.prepared_source_bank import PreparedSourceBank
from immich_memories.config.loader import Config
from immich_memories.generate import GenerationParams
from immich_memories.generate_beat_redraws import with_film_rate
from immich_memories.generate_clips import extract_clips
from immich_memories.processing.download_coordinator import DownloadCoordinator
from immich_memories.processing.probe_cache import ProbeCache
from immich_memories.processing.source_preparation import prepare_sources
from tests.conftest import make_clip
from tests.immich_fakes import fake_immich_client


def _video_cut(directory: Path, workers: int) -> GenerationParams:
    config = Config()
    config.hardware.enabled = False
    config.analysis.source_prepare_workers = workers
    config.effects.level = "off"
    clips = []
    for colour in ("red", "green", "blue"):
        clip = make_clip(colour, width=320, height=180, duration=6, codec="h264")
        path = directory / f"{colour}.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color={colour}:s=320x180:r=30:d=6",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=48000:d=6",
                "-c:v",
                "libx264",
                "-vf",
                "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709",
                "-c:a",
                "aac",
                str(path),
            ],
            check=True,
        )
        clip.asset.checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        clip.local_path = str(path)
        clips.append(clip)
    return GenerationParams(
        clips=clips,
        config=config,
        output_path=directory / "film.mp4",
        clip_segments={clip.asset.id: (1.3, 3.8) for clip in clips},
    )


@pytest.mark.parametrize("workers", [1, 2])
def test_workers_and_film_rate_probe_each_segment_once_even_on_bank_hits(
    tmp_path, monkeypatch, workers
):
    params = _video_cut(tmp_path, workers)
    bank = PreparedSourceBank(tmp_path / "bank", max_bytes=10**8)
    original = subprocess.run
    probes = []

    def counted(command, *args, **kwargs):
        if command[0] == "ffprobe" and "-show_entries" in command:
            probes.append(Path(command[-1]))
        return original(command, *args, **kwargs)

    # WHY: count actual ffprobe children without replacing their answers or the source workers.
    monkeypatch.setattr(subprocess, "run", counted)
    hashes = []
    for run in ("cold", "warm"):
        scratch = tmp_path / run
        scratch.mkdir()
        cache = ProbeCache()
        probes.clear()
        # WHY: all sources are local. Only the worker client lifecycle needs an Immich stand-in.
        prepared = extract_clips(
            params,
            None,
            scratch,
            download_coordinator=DownloadCoordinator(fake_immich_client, None, workers),
            probe_cache=cache,
            prepared_sources=bank,
            scratch_dir=scratch,
        )
        assert with_film_rate(params, prepared, cache).photo_fps == 30
        assert [clip.asset_id for clip in prepared] == ["red", "green", "blue"]
        for clip in prepared:
            assert (
                clip.duration,
                clip.input_seek,
                clip.head_reach,
                clip.tail_reach,
            ) == pytest.approx((2.5, 0, 0, 0.15))
            video = cache.get(clip.path)
            assert (video.color_transfer, video.rotation, video.audio_codec) == ("bt709", 0, "aac")
        assert sorted(probes) == sorted(clip.path.resolve() for clip in prepared)
        hashes.append([hashlib.sha256(clip.path.read_bytes()).digest() for clip in prepared])
    assert bank.taken == 3
    assert hashes[0] == hashes[1]


def test_failed_worker_leaves_no_probe_for_the_collector(tmp_path):
    source = tmp_path / "broken.mp4"
    source.write_bytes(b"not an mp4")
    clip = make_clip("broken")
    clip.local_path = str(source)
    params = GenerationParams(clips=[clip], config=Config(), output_path=tmp_path / "film.mp4")
    cache = ProbeCache()

    # WHY: the worker reads a broken local file without contacting Immich.
    assert (
        extract_clips(
            params,
            None,
            tmp_path,
            download_coordinator=DownloadCoordinator(fake_immich_client, None, 1),
            probe_cache=cache,
            scratch_dir=tmp_path,
        )
        == []
    )
    assert cache.export_entry(source) is None


def test_fast_source_finishes_while_slow_source_is_still_waiting():
    release = Event()
    opened, closed = [], []

    # WHY: The client is the external resource; each worker must own and close its own.
    @contextmanager
    def client():
        owner = get_ident()
        opened.append(owner)
        try:
            yield owner
        finally:
            closed.append(get_ident())

    def prepare(owner, item):
        assert owner == get_ident()
        if item == "slow":
            assert release.wait(timeout=5)
        return item.upper()

    ready = prepare_sources(["slow", "fast"], client=client, prepare=prepare, workers=2)
    try:
        assert next(ready) == (1, "FAST")
    finally:
        release.set()
    assert list(ready) == [(0, "SLOW")]
    assert sorted(opened) == sorted(closed)
    assert len(set(opened)) == 2


def test_shared_source_is_downloaded_once_across_preparation_workers(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from immich_memories.processing.download_coordinator import DownloadTarget

    calls = []
    source = tmp_path / "source.mov"
    source.write_bytes(b"fixture")

    # WHY: The download writes are replaced; both workers use the real coordinator.
    def download(_client, asset):
        calls.append(asset.id)
        return source

    coordinator = DownloadCoordinator(lambda: None, None, 2, download_operation=download)
    target = DownloadTarget("shared")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: coordinator.sources_for(None, [target]), range(2)))
    assert [result["shared"].path for result in results] == [source, source]
    assert calls == ["shared"]


def test_client_cleanup_failure_is_reported_after_the_last_source():
    @contextmanager
    def client():
        yield None
        raise OSError("client cleanup failed")

    ready = prepare_sources(["only"], client=client, prepare=lambda _, item: item, workers=1)
    assert next(ready) == (0, "only")
    with pytest.raises(OSError, match="client cleanup failed"):
        next(ready)


def test_closing_a_backpressured_iterator_stops_admission_and_closes_clients():
    from threading import Lock

    saturated = Event()
    lock = Lock()
    prepared, opened, closed = [], [], []

    @contextmanager
    def client():
        owner = get_ident()
        opened.append(owner)
        try:
            yield owner
        finally:
            closed.append(get_ident())

    def prepare(owner, item):
        assert owner == get_ident()
        with lock:
            prepared.append(item)
            # One delivered result, two queued results, two producers blocked on publish.
            if len(prepared) == 5:
                saturated.set()
        return item

    ready = prepare_sources(list(range(100)), client=client, prepare=prepare, workers=2)
    try:
        next(ready)
        assert saturated.wait(timeout=5)
    finally:
        ready.close()
    assert len(prepared) == 5
    assert sorted(opened) == sorted(closed)
    assert len(opened) == 2


def test_preparation_failure_closes_all_worker_resources():
    closed = []

    @contextmanager
    def client():
        try:
            yield None
        finally:
            closed.append(get_ident())

    def prepare(_, item):
        raise RuntimeError("cannot prepare source")

    with pytest.raises(RuntimeError, match="cannot prepare source"):
        list(prepare_sources([1, 2], client=client, prepare=prepare, workers=2))
    assert len(closed) == 2
