"""One month whose reading cannot be made must not hold back the older ones.

The readings here are the production ones (`_bank_month_readings`) over the real store: the
source pass, the screen/document gate, the episode reader and the account writer. Only Immich
and the text model stand in.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from unittest.mock import patch

import httpx
import pytest

from immich_memories.api.immich import ImmichStoppedAnswering
from immich_memories.api.models import AssetType, ExifInfo, ServerInfo
from immich_memories.automation.library_fill import (
    FillEnd,
    FillReport,
    LibraryFill,
    _bank_month_readings,
)
from immich_memories.store.library_catalogue import CatalogueStore
from tests.annotation_rows import add_rows, annotation_store
from tests.library_fill_fakes import (
    START,
    Clock,
    Preparation,
    immich,
    library,
    metadata_only,
    ports,
)


class TextModel:
    """Answers an episode or an account request; fails `fail_accounts` account requests."""

    def __init__(self, fail_accounts: int = 0) -> None:
        self.asked: list[str] = []
        self._fail_accounts = fail_accounts

    def __call__(self, prompt: str) -> str:
        if "EACH of these exact keys: " not in prompt:
            self.asked.append("episode")
            return json.dumps(
                {
                    "what_happened": "A walk by the lake.",
                    "representatives": [{"picture": 1, "reason": "Shows the lake."}],
                    "notable_moments": [],
                    "cull": [],
                }
            )
        self.asked.append("account")
        if self._fail_accounts:
            self._fail_accounts -= 1
            return "no answer"
        keys = prompt.split("EACH of these exact keys: ")[1].split(".\n")[0].split(", ")
        return json.dumps({"accounts": dict.fromkeys(keys, "A quiet month by the lake.")})


def _with_reader():
    config = metadata_only()
    config.editorial.reader = "model"
    config.llm.model = "a-text-model"
    # The document detector's labels, which the screen/document gate reads.
    config.editorial.detectors_enabled = True
    return config


def _camera_pictures(per_month: dict[str, int]):
    camera = ExifInfo(make="Apple", model="iPhone", exifImageWidth=4032, exifImageHeight=3024)
    return [
        # A few hours apart, so each picture is an episode of its own.
        p.model_copy(
            update={
                # An id that is not also a date, which an annotation line would withhold.
                "id": f"pic-{index}",
                "exif_info": camera,
                "width": 4032,
                "height": 3024,
                "file_created_at": p.file_created_at + timedelta(hours=5 * index),
            }
        )
        for index, p in enumerate(library(per_month))
    ]


def _client(pictures):
    client = immich(pictures)

    def stills(window, **_kwargs):
        return [
            p
            for p in pictures
            if p.type == AssetType.IMAGE
            and window.start <= p.file_created_at.replace(tzinfo=None) <= window.end
        ]

    client.get_photos_for_date_range.side_effect = stills
    client.get_live_photos_for_date_range.return_value = []
    client.get_videos_for_date_range.return_value = []
    client.generated_asset_ids.return_value = frozenset()
    client.get_current_user.return_value.id = None
    client.get_albums.return_value = []
    client.get_server_info.return_value = ServerInfo(major=2, minor=1, patch=0)
    return client


def _night(pictures, model=None, bank_readings=_bank_month_readings):
    clock = Clock()
    store = annotation_store()
    # WHY: the text model, an HTTP service.
    with patch(
        "immich_memories.analysis.runtime.period_accounts.catalogue_requester",
        return_value=model or TextModel(),
    ):
        return LibraryFill(
            _client(pictures),
            _with_reader(),
            store,
            deadline=START + timedelta(hours=4),
            busy=lambda: False,
            clock=clock,
            ports=ports(pictures, Preparation(store, clock), bank_readings=bank_readings),
        ).run()


def _call_it_a_logo(asset_id: str) -> None:
    add_rows(
        annotation_store(),
        "head_facts",
        {
            "asset_id": asset_id,
            "head": "doc_docling",
            "version": _with_reader().editorial.active_head_versions["doc_docling"],
            "label": "logo",
        },
    )


def _account(month: str):
    return CatalogueStore(annotation_store()).fullest("month", month)


def test_a_month_of_only_screens_and_documents_does_not_hold_back_an_older_one(caplog):
    pictures = _camera_pictures({"2026-10": 1, "2026-11": 1})
    _call_it_a_logo("pic-1")

    report = _night(pictures)

    assert (report.ended, report.prepared, report.remaining) == (FillEnd.DONE, 2, 0)
    assert report.readings_skipped == 0
    assert _account("2026-10") is not None
    assert _account("2026-11") is None
    assert "ValueError" not in caplog.text


def test_a_month_whose_account_never_comes_is_skipped_and_the_older_one_is_read(caplog):
    pictures = _camera_pictures({"2026-10": 1, "2026-11": 2})
    # Two episodes need an account of their own; the writer asks three times, then raises.
    model = TextModel(fail_accounts=3)

    with caplog.at_level(logging.WARNING, logger="immich_memories.automation.library_fill"):
        report = _night(pictures, model)

    assert model.asked.count("account") == 3
    assert (report.ended, report.readings, report.readings_remaining) == (FillEnd.DONE, 1, 1)
    assert report.readings_skipped == 1
    assert _account("2026-10") is not None
    [line] = [r.getMessage() for r in caplog.records if "skipped" in r.getMessage()]
    assert "2026-11" in line
    assert "ValueError at immich_memories.analysis.reading.library_catalogue:" in line
    assert "incomplete after three" not in caplog.text


def test_the_summary_says_how_many_months_were_skipped():
    report = FillReport(
        START, START, START, FillEnd.DEADLINE, 12, 30, 3, 41, reached="2026-09", readings_skipped=2
    )

    assert report.line() == (
        "Library preparation: 12 pictures prepared, 30 left; 3 month readings banked, 41 to go, "
        "2 skipped on an error (stopped at the deadline, back to 2026-09)"
    )
    assert FillReport.from_dict(report.to_dict()) == report


def test_a_report_kept_before_months_were_skipped_still_reads():
    kept = FillReport(START, START, START, FillEnd.DONE, 1, 0).to_dict()
    del kept["readings_skipped"]

    assert FillReport.from_dict(kept).readings_skipped == 0


def _http_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://model.test/v1/chat/completions")
    return httpx.HTTPStatusError(
        "refused", request=request, response=httpx.Response(status, request=request)
    )


@pytest.mark.parametrize(
    ("error", "ended"),
    [
        (httpx.ConnectError("refused"), FillEnd.ENDPOINT),
        (_http_error(503), FillEnd.ENDPOINT),
        (_http_error(401), FillEnd.ERROR),
        (ImmichStoppedAnswering("gone"), FillEnd.ERROR),
    ],
)
def test_a_service_that_is_down_still_ends_the_night(error, ended):
    asked: list[str] = []

    def bank(_client, _config, month: str) -> bool:
        asked.append(month)
        raise error

    report = _night(_camera_pictures({"2026-10": 1, "2026-11": 1}), bank_readings=bank)

    assert asked == ["2026-11"]
    assert (report.ended, report.readings_skipped) == (ended, 0)


def test_a_month_the_model_refuses_as_too_long_is_skipped():
    asked: list[str] = []

    def bank(_client, _config, month: str) -> bool:
        asked.append(month)
        if month == "2026-11":
            raise _http_error(400)
        return True

    report = _night(_camera_pictures({"2026-10": 1, "2026-11": 1}), bank_readings=bank)

    assert asked == ["2026-11", "2026-10"]
    assert (report.ended, report.readings, report.readings_skipped) == (FillEnd.DONE, 1, 1)
