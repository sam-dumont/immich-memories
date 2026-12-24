"""One month whose reading cannot be made must not hold back the older ones.

The readings here are the production ones (`bank_month_readings`) over the real store: the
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
import sqlalchemy as sa

from immich_memories.analysis.captions.contract import DESCRIPTION_MODEL
from immich_memories.analysis.preparation.acquire import PreparationResult
from immich_memories.analysis.preparation.previews import PREVIEW_UNAVAILABLE
from immich_memories.api.immich import ImmichAPIError, ImmichStoppedAnswering
from immich_memories.api.models import AssetType, ExifInfo, ServerInfo
from immich_memories.automation.library_fill import (
    FillEnd,
    FillReport,
    LibraryFill,
)
from immich_memories.automation.month_omissions import MonthOmissions
from immich_memories.automation.month_readings import MonthReading, bank_month_readings
from immich_memories.db.tables import library_overviews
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
    """The text model behind `query_llm`: reads an episode or writes an account.

    `on_day` maps a day an episode's evidence names to what the model does there: a string is
    its answer, an exception its failure. `fail_accounts` account requests get no account.
    """

    def __init__(self, fail_accounts: int = 0, on_day: dict[str, str | Exception] | None = None):
        self.asked: list[str] = []
        self._fail_accounts = fail_accounts
        self._on_day = on_day or {}

    async def __call__(self, prompt: str, _config, **_options) -> str:
        if "EACH of these exact keys: " in prompt:
            self.asked.append("account")
            if self._fail_accounts:
                self._fail_accounts -= 1
                return "no answer"
            keys = prompt.split("EACH of these exact keys: ")[1].split(".\n")[0].split(", ")
            return json.dumps({"accounts": dict.fromkeys(keys, "A quiet month by the lake.")})
        self.asked.append("episode")
        for day, answer in self._on_day.items():
            if day in prompt:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        return json.dumps(
            {
                "what_happened": "A walk by the lake.",
                "representatives": [{"picture": 1, "reason": "Shows the lake."}],
                "notable_moments": [],
                "cull": [],
            }
        )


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
        # A day apart, so each picture is an episode of its own.
        p.model_copy(
            update={
                # An id that is not also a date, which an annotation line would withhold.
                "id": f"pic-{index}",
                "exif_info": camera,
                "width": 4032,
                "height": 3024,
                "file_created_at": p.file_created_at + timedelta(days=int(p.id[-2:])),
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


def _night(pictures, model=None, bank_readings=bank_month_readings, prepare=None):
    clock = Clock()
    store = annotation_store()
    # WHY: the text model, an HTTP service.
    with patch(
        "immich_memories.analysis.judgments.text_gateway.query_llm", new=model or TextModel()
    ):
        return LibraryFill(
            _client(pictures),
            _with_reader(),
            store,
            deadline=START + timedelta(hours=4),
            busy=lambda: False,
            clock=clock,
            ports=ports(
                pictures, prepare or Preparation(store, clock), bank_readings=bank_readings
            ),
        ).run()


def _account(month: str):
    return CatalogueStore(annotation_store()).fullest("month", month)


def test_a_month_of_only_screens_and_documents_does_not_hold_back_an_older_one(caplog):
    pictures = _camera_pictures({"2026-10": 1, "2026-11": 1})
    _label("pic-1", "doc_docling", "logo")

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
        START,
        START,
        START,
        FillEnd.DEADLINE,
        12,
        30,
        3,
        41,
        reached="2026-09",
        readings_skipped=2,
        unreadable=4,
    )

    assert report.line() == (
        "Library preparation: 12 pictures prepared, 30 left, 4 can't be read; 3 month readings banked, 41 to go, "
        "2 skipped on an error (stopped at the deadline, back to 2026-09)"
    )
    assert FillReport.from_dict(report.to_dict()) == report


def test_a_report_kept_before_months_were_skipped_still_reads():
    kept = FillReport(START, START, START, FillEnd.DONE, 1, 0).to_dict()
    del kept["readings_skipped"], kept["unreadable"]

    read = FillReport.from_dict(kept)
    assert (read.readings_skipped, read.unreadable) == (0, 0)


def _http_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://model.test/v1/chat/completions")
    return httpx.HTTPStatusError(
        "refused", request=request, response=httpx.Response(status, request=request)
    )


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectError("x"), httpx.ReadTimeout("x"), _http_error(503), _http_error(401)],
    ids=["connection", "timeout", "unavailable", "key rejected"],
)
def test_a_text_model_that_answers_nothing_ends_the_night(error):
    model = TextModel(on_day={"2026-": error})

    report = _night(_camera_pictures({"2026-09": 1, "2026-10": 1, "2026-11": 1}), model)

    # The second month with no answer proves it; the third is never asked.
    assert report.ended is FillEnd.ENDPOINT
    assert (report.reached, report.readings_remaining) == ("2026-10", 3)


def test_a_text_model_down_on_the_last_month_left_is_reported():
    report = _night(
        _camera_pictures({"2026-11": 1}), TextModel(on_day={"2026-": httpx.ReadTimeout("x")})
    )

    assert (report.ended, report.readings_remaining) == (FillEnd.ENDPOINT, 1)


def test_immich_going_away_ends_the_night():
    asked: list[str] = []

    def bank(_client, _config, month: str, _left_out) -> MonthReading:
        asked.append(month)
        raise ImmichStoppedAnswering("gone")

    report = _night(_camera_pictures({"2026-10": 1, "2026-11": 1}), bank_readings=bank)

    assert (asked, report.ended) == (["2026-11"], FillEnd.ERROR)


def test_a_month_whose_every_episode_was_refused_is_done_and_never_asked_again():
    pictures = _camera_pictures({"2026-10": 1, "2026-11": 1})
    refuses = {"2026-11-": "{}"}

    first = _night(pictures, TextModel(on_day=refuses))
    again = TextModel(on_day=refuses)
    second = _night(pictures, again)

    assert (first.ended, first.readings, first.readings_remaining) == (FillEnd.DONE, 1, 0)
    assert _account("2026-10") is not None
    assert (second.ended, second.readings_remaining, again.asked) == (FillEnd.DONE, 0, [])


def _mark_undescribable(asset_id: str) -> None:
    add_rows(
        annotation_store(),
        "description_unavailable",
        {
            "asset_id": asset_id,
            "model": DESCRIPTION_MODEL,
            "source": "s",
            "version": "v",
            "producer_key": "k",
            "preview_sha256": "p",
            "image_sha256": "i",
            "request_sha256": "r",
            "request_json": "{}",
            "attempts_json": "[]",
            "written_at": START.isoformat(),
        },
    )


def _label(asset_id: str, head: str, label: str) -> None:
    version = _with_reader().editorial.active_head_versions[head]
    add_rows(
        annotation_store(),
        "head_facts",
        {"asset_id": asset_id, "head": head, "version": version, "label": label, "confidence": 0.9},
    )


@pytest.mark.feature("prepare.library")
def test_a_library_of_every_awkward_month_is_walked_to_its_oldest():
    pictures = _camera_pictures(
        {
            "2026-01": 1,  # the oldest, an ordinary one
            "2026-02": 1,  # the model answers only that the request is too long
            "2026-03": 1,  # its one request times out
            "2026-04": 2,  # one episode refused, one that times out
            "2026-05": 2,  # one episode refused, one read
            "2026-06": 1,  # held by the exposure head: private to a film, still readable
            "2026-07": 1,  # no caption: the caption model could not describe it
            "2026-08": 1,  # one picture, its only episode refused
            "2026-09": 2,  # nothing but documents
        }
    )
    of = {}
    for p in pictures:
        of.setdefault(f"{p.file_created_at:%Y-%m}", []).append(p)
    for p in of["2026-09"]:
        _label(p.id, "doc_docling", "logo")
    _mark_undescribable(of["2026-07"][0].id)
    _label(of["2026-06"][0].id, "nsfw_marqo", "yes")

    def day(month: str, index: int = 0) -> str:
        return f"{of[month][index].file_created_at:%Y-%m-%d}"

    awkward: dict[str, str | Exception] = {
        day("2026-08"): "{}",
        day("2026-05"): "{}",
        day("2026-04"): "{}",
        day("2026-04", 1): httpx.ReadTimeout("x"),
        day("2026-03"): httpx.ReadTimeout("x"),
        day("2026-02"): _http_error(400),
    }

    first = _night(pictures, TextModel(on_day=awkward))

    banked = [month for month in sorted(of) if _account(month) is not None]
    assert banked == ["2026-01", "2026-05", "2026-06", "2026-07"]
    assert (first.ended, first.prepared, first.remaining) == (FillEnd.DONE, 12, 0)
    # Left for the next night: the months whose requests failed.
    assert (first.readings, first.readings_remaining, first.readings_skipped) == (4, 3, 3)

    recovered = TextModel(on_day={k: v for k, v in awkward.items() if v == "{}"})
    second = _night(pictures, recovered)

    assert (second.ended, second.readings, second.readings_remaining) == (FillEnd.DONE, 3, 0)
    assert _account("2026-02") and _account("2026-03") and _account("2026-04")


@pytest.mark.parametrize("producer", ["caption", "preview", "faces"])
def test_a_lone_picture_a_producer_fails_on_is_left_for_later(producer):
    pictures = _camera_pictures({"2026-10": 1, "2026-11": 1})
    banks = Preparation(annotation_store(), Clock())

    def prepare(client, config, assets):
        [asset] = assets
        if asset.id == "pic-0":
            return banks(client, config, assets)
        return PreparationResult(
            requested=1, missing_by_producer={}, failures={f"{producer}:{asset.id}": "no answer"}
        )

    report = _night(pictures, prepare=prepare)

    assert (report.ended, report.prepared, report.remaining) == (FillEnd.DONE, 1, 1)
    assert _account("2026-10") is not None


def test_previews_failing_because_immich_is_down_end_the_night():
    pictures = _camera_pictures({"2026-10": 1, "2026-11": 1})
    asked: list[str] = []

    def prepare(client, _config, assets):
        client.get_server_info.side_effect = ImmichAPIError("cannot reach Immich")
        asked.extend(a.id for a in assets)
        return PreparationResult(
            requested=1, missing_by_producer={}, failures={f"preview:{asked[-1]}": "refused"}
        )

    report = _night(pictures, prepare=prepare)

    assert (report.ended, asked) == (FillEnd.ENDPOINT, ["pic-1"])


class _Unreadable:
    """A preparation that banks every picture but the ones Immich answers 404 for."""

    def __init__(self, *refused: str) -> None:
        self.refused = set(refused)
        self.asked: list[str] = []
        self._banks = Preparation(annotation_store(), Clock())

    def __call__(self, client, config, assets):
        self.asked += [a.id for a in assets]
        self._banks(client, config, [a for a in assets if a.id not in self.refused])
        gone = {a.id: PREVIEW_UNAVAILABLE for a in assets if a.id in self.refused}
        return PreparationResult(
            requested=len(assets), missing_by_producer={}, failures={}, unservable_sources=gone
        )


def _accounts(month: str) -> list[str]:
    t = library_overviews
    with annotation_store().connect() as connection:
        rows = connection.execute(
            sa.select(t.c.node_key).where(t.c.kind == "month", t.c.period == month)
        )
        return [str(key) for key in rows.scalars()]


@pytest.mark.feature("prepare.library")
def test_a_month_is_read_without_a_picture_immich_answers_404_for():
    pictures = _camera_pictures({"2026-10": 1, "2026-11": 3})
    prepare = _Unreadable("pic-2")

    first = _night(pictures, prepare=prepare)

    assert (first.ended, first.prepared, first.remaining, first.unreadable) == (
        FillEnd.DONE,
        3,
        0,
        1,
    )
    assert (first.readings, first.readings_remaining) == (2, 0)
    account = _account("2026-11")
    assert account is not None and len(account.children) == 2

    # Tried again the next night, and nothing is asked of the text model for it.
    again, model = _Unreadable("pic-2"), TextModel()
    second = _night(pictures, model, prepare=again)

    assert (again.asked, model.asked) == (["pic-2"], [])
    assert (second.readings, second.readings_remaining, second.unreadable) == (0, 0, 1)


def test_a_picture_repaired_in_immich_gets_its_month_read_again_once():
    pictures = _camera_pictures({"2026-11": 3})
    _night(pictures, prepare=_Unreadable("pic-2"))
    [without] = _accounts("2026-11")

    repaired = _night(pictures)

    assert (repaired.prepared, repaired.unreadable, repaired.readings) == (1, 0, 1)
    account = _account("2026-11")
    assert account is not None and len(account.children) == 3
    # The account written without it is gone, so nothing can read it back.
    assert _accounts("2026-11") == [account.key] and account.key != without

    model = TextModel()
    after = _night(pictures, model)
    assert (after.readings, after.readings_remaining, model.asked) == (0, 0, [])


def test_a_picture_a_film_prepared_in_between_gets_its_month_read_again():
    pictures = _camera_pictures({"2026-11": 3})
    _night(pictures, prepare=_Unreadable("pic-2"))
    film = Preparation(annotation_store(), Clock())
    film(None, _with_reader(), pictures)

    repaired = _night(pictures, prepare=film)

    assert repaired.readings == 1
    account = _account("2026-11")
    assert account is not None and len(account.children) == 3


def test_a_month_read_again_that_the_model_refuses_is_not_asked_for_ever():
    pictures = _camera_pictures({"2026-11": 1})
    _night(pictures, prepare=_Unreadable())
    MonthOmissions(annotation_store()).settle("2026-11", account="old", left_out=["pic-0"])
    _label("pic-0", "doc_docling", "logo")

    _night(pictures)

    assert MonthOmissions(annotation_store()).pictures("2026-11") == frozenset()


def test_a_month_of_nothing_but_a_picture_that_cannot_be_read_waits_for_it():
    pictures = _camera_pictures({"2026-10": 1, "2026-11": 1})
    model = TextModel()

    report = _night(pictures, model, prepare=_Unreadable("pic-1"))

    assert (report.ended, report.unreadable, model.asked) == (FillEnd.DONE, 1, ["episode"])
    assert _account("2026-11") is None

    assert _night(pictures).readings == 1
    assert _account("2026-11") is not None


def test_a_month_with_nothing_to_read_asks_the_model_nothing_on_later_nights():
    pictures = _camera_pictures({"2026-11": 1})
    _label("pic-0", "doc_docling", "logo")
    _night(pictures)
    model = TextModel()

    second = _night(pictures, model)

    assert (second.ended, second.readings_remaining, model.asked) == (FillEnd.DONE, 0, [])
