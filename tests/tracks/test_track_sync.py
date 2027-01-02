"""One owner's recordings, fetched for the days of a film."""

from __future__ import annotations

import io
import zipfile

import httpx
import pytest

from immich_memories.config.loader import Config
from immich_memories.tracking import timing
from immich_memories.tracks.film import find_film_tracks
from immich_memories.tracks.library import TrackLibrary
from immich_memories.tracks.saved_routes import load_film_routes
from tests.tracks.outings import DAY, out
from tests.tracks.synthetic import fit, gpx, tcx
from tests.tracks.test_film import assets


def make_film(folder, *, windows=(DAY,)):
    library = TrackLibrary(folder / "tracks")
    with timing.collecting() as recorded:
        find_film_tracks(
            Config(),
            assets(out(25), 30),
            windows=windows,
            memory_type="trip",
            subjects=("Somebody",),
            shown=(),
            client=None,
            attempt_dir=folder / "cut",
            library=library,
        )
    return library, recorded.diagnostics.get("tracks")


def serve(monkeypatch, replies):
    calls = []

    def next_reply(request):
        calls.append(request)
        return replies[len(calls) - 1]

    # WHY: the only fake is the activity provider at the HTTP boundary.
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_kw: httpx.MockTransport(next_reply))
    return calls


def archived(payload):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("nested/private.fit", payload)
    return data.getvalue()


def test_garmin_track_reaches_the_cut_that_asked_for_it(monkeypatch, tmp_path):
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__GARMIN__API_KEY", "example-key")
    payload = fit(out(25))
    calls = serve(
        monkeypatch,
        [
            httpx.Response(200, text="header.body.signature\n"),
            httpx.Response(
                200, json=[{"activityId": 123, "startTimeLocal": "2024-06-01 08:00:00"}]
            ),
            httpx.Response(200, content=archived(payload)),
        ],
    )

    library, counts = make_film(tmp_path)

    assert [r.url.path for r in calls] == [
        "/personalapitoken-service/personal-api/personal-api-key/token",
        "/activitylist-service/activities/search/activities",
        "/download-service/files/activity/123",
    ]
    assert all(r.url.host == "personal.connectapi.garmin.com" for r in calls)
    assert calls[0].method == "POST"
    assert calls[0].headers["Authorization"] == "ApiKey example-key"
    assert all(r.headers["Authorization"] == "Bearer header.body.signature" for r in calls[1:])
    assert calls[1].url.params["startDate"] == calls[1].url.params["endDate"] == "2024-06-01"
    assert counts["used"] == 1
    assert load_film_routes(tmp_path / "cut", library).days
    (saved,) = library.folder.glob("*.fit")
    assert saved.read_bytes() == payload
    assert "private" not in saved.name


def test_intervals_downloads_the_original_for_just_the_selected_days(monkeypatch, tmp_path):
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__INTERVALS__API_KEY", "example-key")
    payload = fit(out(25))
    calls = serve(
        monkeypatch,
        [
            httpx.Response(
                200,
                json=[
                    {},
                    {"id": "i9", "source": "STRAVA"},
                    {"id": "i8", "source": "MANUAL"},
                    {"id": "i7", "source": "UPLOAD", "start_date_local": "2024-06-02T08:00:00"},
                    {"id": "i6", "source": "UPLOAD", "start_date_local": "2024-06-01T08:00:00"},
                ],
            ),
            httpx.Response(200, content=payload),
        ],
    )

    library, counts = make_film(tmp_path)

    assert [r.url.path for r in calls] == [
        "/api/v1/athlete/0/activities",
        "/api/v1/activity/i6/file",
    ]
    assert all(r.url.host == "intervals.icu" for r in calls)
    assert all(r.headers["Authorization"] == "Basic QVBJX0tFWTpleGFtcGxlLWtleQ==" for r in calls)
    assert calls[0].url.params["oldest"] == calls[0].url.params["newest"] == "2024-06-01"
    assert counts["used"] == 1
    assert library.kept.count() == 1


def test_rejected_key_does_not_hide_existing_files_or_the_other_source(
    monkeypatch, tmp_path, caplog
):
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__GARMIN__API_KEY", "bad-key")
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__INTERVALS__API_KEY", "example-key")
    library = TrackLibrary(tmp_path / "tracks")
    library.add(fit(out(25)), "old.fit")
    calls = serve(
        monkeypatch,
        [
            httpx.Response(401, text="the key bad-key was rejected"),
            httpx.Response(
                200,
                json=[{"id": "i6", "source": "UPLOAD", "start_date_local": "2024-06-01T08:00:00"}],
            ),
            httpx.Response(200, content=fit(out(25))),
        ],
    )

    _, counts = make_film(tmp_path)

    assert len(calls) == 3
    assert counts["used"] == 1
    assert counts["sync"]["garmin"]["failed"] == "authorization"
    assert counts["sync"]["intervals"]["duplicates"] == 1
    assert library.kept.count() == 1
    assert "bad-key" not in repr(counts) + caplog.text
    assert "Garmin" in caplog.text


def test_a_second_cut_reuses_downloads_and_finds_new_activities(monkeypatch, tmp_path):
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__INTERVALS__API_KEY", "example-key")
    first = {"id": "i61000", "source": "GARMIN_CONNECT", "start_date_local": "2024-06-01T08:00:00"}
    second = {"id": "i62000", "source": "UPLOAD", "start_date_local": "2024-06-01T16:00:00"}
    calls = serve(
        monkeypatch,
        [
            httpx.Response(200, json=[first, first]),
            httpx.Response(200, content=fit(out(25))),
            httpx.Response(200, json=[first, second]),
            httpx.Response(200, content=fit(out(5, hour=8))),
        ],
    )

    make_film(tmp_path)
    library, counts = make_film(tmp_path)

    assert [r.url.path for r in calls if r.url.path.endswith("/file")] == [
        "/api/v1/activity/i61000/file",
        "/api/v1/activity/i62000/file",
    ]
    assert library.kept.count() == 2
    assert counts["sync"]["intervals"]["added"] == 1
    assert any("garmin" in f.name for f in library.folder.glob("*.fit"))
    assert "i61000" not in repr(counts) + str(list(library.folder.iterdir()))


def test_rate_limit_outlasts_a_film_even_when_the_folder_is_empty(monkeypatch, tmp_path):
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__INTERVALS__API_KEY", "example-key")
    calls = serve(monkeypatch, [httpx.Response(429, headers={"Retry-After": "370"})])

    _, first = make_film(tmp_path)
    _, second = make_film(tmp_path)

    assert len(calls) == 1
    assert (
        first["sync"]["intervals"]["failed"]
        == second["sync"]["intervals"]["failed"]
        == "rate_limit"
    )


def test_garmin_warns_before_the_key_expires_and_still_works(monkeypatch, tmp_path, caplog):
    from datetime import date, timedelta

    soon = (date.today() + timedelta(days=4)).isoformat()
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__GARMIN__EXPIRES_ON", soon)
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__GARMIN__API_KEY", "example-key")
    calls = serve(
        monkeypatch,
        [httpx.Response(200, text="header.body.signature"), httpx.Response(200, json=[])],
    )

    _, counts = make_film(tmp_path)

    assert len(calls) == 2
    assert counts["sync"]["garmin"]["expiring"]
    assert "Garmin" in caplog.text and "expires" in caplog.text
    assert soon not in repr(counts) + caplog.text


def test_a_long_search_reaches_page_two_and_skips_a_bad_recording(monkeypatch, tmp_path):
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__GARMIN__API_KEY", "example-key")
    start = "2024-06-01 08:00:00"
    indoor = [
        {"activityId": i, "startTimeLocal": start, "hasPolyline": False} for i in range(1, 100)
    ]
    calls = serve(
        monkeypatch,
        [
            httpx.Response(200, text="header.body.signature"),
            httpx.Response(200, json=indoor),
            httpx.Response(
                200, json=[{"activityId": i, "startTimeLocal": start} for i in (100, 101)]
            ),
            httpx.Response(200, content=b"PK-not-a-zip"),
            httpx.Response(200, content=fit(out(25))),
        ],
    )

    _, counts = make_film(tmp_path)

    assert len(calls) == 5
    assert calls[2].url.params["start"] == "99"
    assert counts["used"] == 1
    assert counts["sync"]["garmin"]["skipped"] == 1


def test_a_slow_service_cannot_keep_a_film_waiting(monkeypatch, tmp_path):
    from immich_memories.tracks import fetch

    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__INTERVALS__API_KEY", "example-key")
    now = [0.0]
    calls = []

    def too_slow(request):
        calls.append(request)
        now[0] += 11
        return httpx.Response(
            200, json=[{"id": "i6", "source": "UPLOAD", "start_date_local": "2024-06-01T08:00:00"}]
        )

    # WHY: let the test clock spend the allowance on a single response without a real wait.
    monkeypatch.setattr(fetch, "monotonic", lambda: now[0])
    # WHY: no activity provider involved in a test.
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_kw: httpx.MockTransport(too_slow))
    _, counts = make_film(tmp_path)

    assert len(calls) == 1
    assert counts["sync"]["intervals"]["failed"] == "timed_out"


def test_config_dumps_cli_and_run_diagnostics_keep_both_keys_private(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from immich_memories.cli import main
    from immich_memories.logging_config import redact_secrets
    from immich_memories.tracking.report_context import record_config

    config_file = tmp_path / "config.yaml"
    monkeypatch.setenv("TEST_INTERVALS_KEY", "intervals-private")
    config_file.write_text(
        "tracks:\n  garmin:\n    api_key: garmin-private\n  intervals:\n    api_key: ${TEST_INTERVALS_KEY}\n"
    )
    config = Config.from_yaml(config_file)
    assert config.tracks.intervals.api_key == "intervals-private"
    with timing.collecting() as recorded:
        record_config(config, {})
        safe = redact_secrets("garmin-private and intervals-private")

    result = CliRunner().invoke(main, ["-c", str(config_file), "config", "show", "tracks"])
    assert result.exit_code == 0
    assert "***" in result.output
    shown = (
        safe + result.output + repr(recorded.diagnostics) + config.model_dump_json() + repr(config)
    )
    assert "garmin-private" not in shown and "intervals-private" not in shown


def test_a_local_gpx_wins_over_the_same_activity_from_both_accounts(monkeypatch, tmp_path):
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__GARMIN__API_KEY", "example-garmin")
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__INTERVALS__API_KEY", "example-intervals")
    library = TrackLibrary(tmp_path / "tracks")
    saved = library.add(gpx(out(25)), "original.gpx")
    serve(
        monkeypatch,
        [
            httpx.Response(200, text="header.body.signature"),
            httpx.Response(
                200, json=[{"activityId": 123, "startTimeLocal": "2024-06-01 08:00:00"}]
            ),
            httpx.Response(200, content=archived(fit(out(25)))),
            httpx.Response(
                200,
                json=[{"id": "i6", "source": "UPLOAD", "start_date_local": "2024-06-01T08:00:00"}],
            ),
            httpx.Response(200, content=tcx(out(25))),
        ],
    )

    _, counts = make_film(tmp_path)

    assert counts["sync"]["garmin"]["duplicates"] == counts["sync"]["intervals"]["duplicates"] == 1
    assert counts["used"] == 1
    assert [t.id for t in library.kept.listing().tracks] == [saved.track.id]


def test_an_unconnected_cut_has_no_network_or_sync_files(monkeypatch, tmp_path):
    calls = serve(monkeypatch, [])
    library, counts = make_film(tmp_path)
    assert not calls and not counts
    assert not list(library.folder.glob(".fetch-*"))


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(302, headers={"Location": "https://other.invalid/private"}),
        httpx.Response(500, text="server-secret"),
        httpx.Response(200, text="server-secret"),
    ],
)
def test_bad_replies_and_redirects_stop_without_disclosing_the_key(
    monkeypatch, tmp_path, caplog, reply
):
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__INTERVALS__API_KEY", "example-key")
    calls = serve(monkeypatch, [reply])
    _, counts = make_film(tmp_path)
    assert len(calls) == 1
    assert counts["sync"]["intervals"]["failed"] == "unavailable"
    for private in (
        "example-key",
        "server-secret",
        "other.invalid",
        "QVBJX0tFWTpleGFtcGxlLWtleQ==",
    ):
        assert private not in repr(counts) + caplog.text


def test_expiry_accepts_an_unquoted_yaml_date(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("tracks:\n  garmin:\n    expires_on: 2000-01-02\n")
    assert Config.from_yaml(path).tracks.garmin.expires_soon


def test_a_later_cut_gets_past_activities_without_positions(monkeypatch, tmp_path):
    from immich_memories.tracks import fetch

    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__INTERVALS__API_KEY", "example-key")
    rows = [
        {"id": f"example{i}", "source": "UPLOAD", "start_date_local": "2024-06-01T08:00:00"}
        for i in range(61)
    ]
    now = [0.0]
    indoor = gpx([])
    ride = fit(out(25))

    def reply(request):
        now[0] += 0.3
        if request.url.path.endswith("/activities"):
            return httpx.Response(200, json=rows)
        return httpx.Response(
            200, content=ride if request.url.path.endswith("/example60/file") else indoor
        )

    # WHY: two cuts share a slow provider and each gets ten seconds on the test clock.
    monkeypatch.setattr(fetch, "monotonic", lambda: now[0])
    # WHY: only the provider is simulated, the cut reads and matches the actual files.
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_kw: httpx.MockTransport(reply))

    _, first = make_film(tmp_path)
    assert first["sync"]["intervals"]["failed"] == "timed_out"
    library, second = make_film(tmp_path)

    assert not second["sync"]["intervals"]["failed"]
    assert second["used"] == 1
    assert first["sync"]["intervals"]["skipped"] + second["sync"]["intervals"]["skipped"] == 60
    assert load_film_routes(tmp_path / "cut", library).days
    assert "example" not in (library.folder / ".fetch-intervals.json").read_text()


def test_a_new_reader_rechecks_indoor_recordings(monkeypatch, tmp_path):
    from immich_memories.tracks import fetch

    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__INTERVALS__API_KEY", "example-key")
    rows = [{"id": "i61", "source": "UPLOAD", "start_date_local": "2024-06-01T08:00:00"}]
    calls = serve(
        monkeypatch,
        [
            httpx.Response(200, json=rows),
            httpx.Response(200, content=fit(out(25), detail=58)),
            httpx.Response(200, json=rows),
            httpx.Response(200, json=rows),
            httpx.Response(200, content=fit(out(25))),
        ],
    )

    _, first = make_film(tmp_path)
    assert first["sync"]["intervals"]["skipped"] == 1
    make_film(tmp_path)
    assert len(calls) == 3
    # WHY: a later reader can recognise files the installed version refused.
    monkeypatch.setattr(fetch, "READER_VERSION", fetch.READER_VERSION + 1)
    _, third = make_film(tmp_path)
    assert third["used"] == 1


@pytest.mark.parametrize("reply", [httpx.Response(404), httpx.Response(200, content=b"PK-broken")])
def test_an_unavailable_file_or_a_removed_copy_is_downloaded_again(monkeypatch, tmp_path, reply):
    monkeypatch.setenv("IMMICH_MEMORIES_TRACKS__INTERVALS__API_KEY", "example-key")
    rows = [{"id": "i61", "source": "UPLOAD", "start_date_local": "2024-06-01T08:00:00"}]
    serve(
        monkeypatch,
        [
            httpx.Response(200, json=rows),
            reply,
            httpx.Response(200, json=rows),
            httpx.Response(200, content=fit(out(25))),
            httpx.Response(200, json=rows),
            httpx.Response(200, content=fit(out(25))),
        ],
    )

    _, first = make_film(tmp_path)
    assert first["sync"]["intervals"]["skipped"] == 1
    library, recovered = make_film(tmp_path)
    assert recovered["used"] == 1
    [track] = library.kept.listing().tracks
    assert library.delete(track.id) == 1
    _, restored = make_film(tmp_path)
    assert restored["sync"]["intervals"]["added"] == restored["used"] == 1
