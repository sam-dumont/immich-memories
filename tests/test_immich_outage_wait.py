"""An Immich that restarts is waited for, once for the whole run; a bad file is not."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from immich_memories.api.immich import (
    ImmichAPIError,
    ImmichStoppedAnswering,
    SyncImmichClient,
)
from immich_memories.api.outage import OUTAGE_LIMIT_SECONDS, OutageWatch
from immich_memories.processing.remote_render_budget import STALL_SECONDS
from tests.immich_outage import MINUTE, OutageClock, RestartingImmich, use

IDS = [f"00000000-0000-4000-8000-{n:012d}" for n in range(8)]


def _client(watch: OutageWatch | None) -> SyncImmichClient:
    client = SyncImmichClient("http://immich.test:2283", "secret-key")
    if watch is not None:
        watch.heard_from(client.base_url)
    client.ride_out_outages(watch)
    return client


@pytest.fixture
def clock() -> OutageClock:
    return OutageClock()


@pytest.mark.parametrize("refuses", [True, False], ids=["refused", "503"])
def test_a_download_goes_on_after_a_seven_minute_restart(monkeypatch, clock, tmp_path, refuses):
    immich = RestartingImmich(clock, away=(0, 7 * MINUTE), refuses=refuses)
    use(monkeypatch, immich)
    said: list[tuple[int, int]] = []

    with _client(OutageWatch(announce=lambda *minutes: said.append(minutes))) as client:
        path = client.download_asset(IDS[0], tmp_path / "a.mov")

    assert path.read_bytes() == b"original"
    assert 7 * MINUTE <= clock.now < 8 * MINUTE
    assert said[0] == (0, 15)
    assert (5, 15) in said
    immich.wire.assert_clean()


def test_eight_threads_share_one_check(monkeypatch, clock, tmp_path):
    immich = RestartingImmich(clock, away=(0, 7 * MINUTE))
    use(monkeypatch, immich)
    watch = OutageWatch()

    def fetch(asset_id: str) -> Path:
        with _client(watch) as client:
            return client.download_asset(asset_id, tmp_path / asset_id)

    with ThreadPoolExecutor(max_workers=8) as pool:
        paths = list(pool.map(fetch, IDS))

    assert all(path.read_bytes() == b"original" for path in paths)
    # Each thread may ask once before it learns the run is waiting; then one asks for all.
    assert len(immich.checks) <= len(IDS) + 7 * MINUTE / 10 + 1
    assert watch.unanswered == frozenset()


def test_an_immich_that_stays_away_is_given_up_once(monkeypatch, clock, tmp_path):
    immich = RestartingImmich(clock, away=(0, float("inf")))
    use(monkeypatch, immich)
    watch = OutageWatch()

    with _client(watch) as client:
        for asset_id in IDS[:3]:
            with pytest.raises(httpx.ConnectError):
                client.download_asset(asset_id, tmp_path / asset_id)

    assert watch.unanswered == set(IDS[:3])
    assert OUTAGE_LIMIT_SECONDS <= clock.now < OUTAGE_LIMIT_SECONDS + 2 * MINUTE
    # A render worker that waits must not be taken for one that hangs.
    assert clock.now < STALL_SECONDS


async def test_the_limit_never_overtakes_a_check_that_is_under_way(monkeypatch, clock):
    """The check that ends the outage started in time; the others wait for its answer."""
    # WHY: the wall clock is external.
    monkeypatch.setattr("asyncio.sleep", clock.sleep)
    monkeypatch.setattr("immich_memories.api.outage.run_clock", clock)
    asked: list[float] = []

    async def answers_slowly() -> bool:
        asked.append(clock.now)
        if len(asked) < 3:
            return False
        while clock.now < OUTAGE_LIMIT_SECONDS + MINUTE:
            await clock.sleep(1)
        return True

    watch = OutageWatch()
    requests = [
        watch.request("http://immich.test", asks_server=answers_slowly, file=asset_id)
        for asset_id in IDS[:2]
    ]

    assert await asyncio.gather(*(one.again(refused=False) for one in requests)) == [True, True]
    assert watch.unanswered == frozenset()


def test_a_file_got_after_all_is_not_missing(monkeypatch, clock, tmp_path):
    immich = RestartingImmich(clock, away=(0, 20 * MINUTE))
    use(monkeypatch, immich)
    watch = OutageWatch()

    with _client(watch) as client:
        with pytest.raises(httpx.ConnectError):
            client.download_asset(IDS[0], tmp_path / "a")
        clock.now = 21 * MINUTE
        client.download_asset(IDS[0], tmp_path / "a")

    assert watch.unanswered == frozenset()


@pytest.mark.parametrize("status", [404, 500])
def test_one_bad_file_is_never_waited_for(monkeypatch, clock, tmp_path, status):
    immich = RestartingImmich(clock, bad={IDS[1]: status})
    use(monkeypatch, immich)
    watch = OutageWatch()

    with _client(watch) as client:
        client.download_asset(IDS[0], tmp_path / "a")
        with pytest.raises(httpx.HTTPStatusError):
            client.download_asset(IDS[1], tmp_path / "b")
        client.download_asset(IDS[2], tmp_path / "c")

    assert clock.now < MINUTE
    assert watch.unanswered == frozenset()


def test_several_files_in_a_row_refused_are_immich_not_the_files(monkeypatch, clock, tmp_path):
    """Immich is up and its photo volume is not mounted yet."""
    immich = RestartingImmich(clock, bad=dict.fromkeys(IDS, 500))
    use(monkeypatch, immich)

    async def mounted_after_five_minutes(seconds: float) -> None:
        await OutageClock.sleep(clock, seconds)
        if clock.now >= 5 * MINUTE:
            immich.bad.clear()

    # WHY: the wall clock is external; here it also mounts the volume.
    monkeypatch.setattr("asyncio.sleep", mounted_after_five_minutes)
    with _client(OutageWatch()) as client:
        for asset_id in IDS[:2]:
            with pytest.raises(httpx.HTTPStatusError):
                client.download_asset(asset_id, tmp_path / asset_id)
        assert client.download_asset(IDS[2], tmp_path / "c").read_bytes() == b"original"

    assert clock.now >= 5 * MINUTE


def test_a_preview_waits_too(monkeypatch, clock):
    immich = RestartingImmich(clock, away=(0, 7 * MINUTE))
    use(monkeypatch, immich)

    with _client(OutageWatch(stops_the_run=True)) as client:
        assert client.sibling().get_asset_thumbnail(IDS[0]) == b"original"


def test_a_cut_whose_immich_stays_away_ends_with_the_one_message(monkeypatch, clock):
    immich = RestartingImmich(clock, away=(0, float("inf")))
    use(monkeypatch, immich)

    with (
        _client(OutageWatch(stops_the_run=True)) as client,
        pytest.raises(ImmichStoppedAnswering, match="rerun the same command"),
    ):
        client.get_asset_thumbnail(IDS[0])


def test_an_address_that_never_answered_is_not_waited_for(monkeypatch, clock):
    use(monkeypatch, RestartingImmich(clock, away=(0, float("inf"))))

    with SyncImmichClient("http://wrong.test:2283", "secret-key") as client:
        client.ride_out_outages(OutageWatch(stops_the_run=True))
        with pytest.raises(ImmichAPIError, match="has not answered yet"):
            client.get_server_info()

    assert clock.now < MINUTE


def test_a_render_goes_on_past_reads_it_can_do_without(monkeypatch, clock):
    immich = RestartingImmich(clock, away=(0, float("inf")))
    use(monkeypatch, immich)

    with _client(OutageWatch()) as client:
        for asset_id in IDS:
            with pytest.raises(ImmichAPIError):
                client.get_asset_faces(asset_id)


def test_the_upload_waits_and_looks_before_it_sends_the_film_again(monkeypatch, clock, tmp_path):
    """The film may have landed before the connection dropped."""
    clock_away = RestartingImmich(clock, away=(1, 7 * MINUTE))
    sent: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if clock_away.is_away:
            raise httpx.ConnectError("Connection refused", request=request)
        if path.endswith("/server/version"):
            return httpx.Response(200, json={"major": 3, "minor": 0, "patch": 0})
        if path.endswith("/bulk-upload-check"):
            return httpx.Response(200, json={"results": [{"id": "upload", "assetId": IDS[0]}]})
        if path == "/api/assets":
            sent.append(path)
            clock.now = 2.0
            raise httpx.ReadError("reset", request=request)
        return httpx.Response(200, json={})

    clock_away.wire.handler = answer
    use(monkeypatch, clock_away)
    film = tmp_path / "film.mp4"
    film.write_bytes(b"film")

    with _client(OutageWatch()) as client:
        assert client.upload_asset(film) == IDS[0]

    assert sent == ["/api/assets"]


def test_a_run_that_stops_does_not_wait(monkeypatch, clock, tmp_path):
    immich = RestartingImmich(clock, away=(0, float("inf")))
    use(monkeypatch, immich)
    watch = OutageWatch()
    watch.abandon()

    with _client(watch) as client, pytest.raises(httpx.ConnectError):
        client.download_asset(IDS[0], tmp_path / "a")

    assert clock.now < MINUTE


def test_without_a_run_a_client_still_fails_after_its_own_retries(monkeypatch, clock, tmp_path):
    immich = RestartingImmich(clock, away=(0, 7 * MINUTE))
    use(monkeypatch, immich)

    with _client(None) as client, pytest.raises(httpx.ConnectError):
        client.download_asset(IDS[0], tmp_path / "a")

    assert clock.now == 45
