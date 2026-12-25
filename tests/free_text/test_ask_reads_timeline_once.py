"""A sentence reads Immich's timeline once, and films the pictures it always did.

Three steps of one `generate --ask` need the library's pictures: what is not prepared yet, the
rule preview and the cut. Each used to read the whole timeline (a household run did it five
times). The server below answers as Immich does, and counts how often it lists one picture
from the middle of the library. Every picture and word is invented.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import httpx
import pytest
import yaml
from click.testing import CliRunner

from immich_memories.free_text.lexicon import WordNetLexicon
from tests.free_text.banked import QuestionAsker
from tests.free_text.prepared_store import bank_prepared
from tests.free_text.test_generate_ask import ANSWERS
from tests.household_fake import OWNERS, USERS, immich_config
from tests.immich_fakes import ImmichWire

_FIRST = datetime(2019, 3, 1, 12, tzinfo=UTC)
# A camera whose clock runs ahead: in the store and in the pool, past the period "along the years".
_AHEAD = datetime.combine(date.today() + timedelta(days=400), datetime.min.time(), tzinfo=UTC)


def _id(name: str) -> str:
    return str(uuid5(NAMESPACE_URL, name))


def _picture(name: str, account: str, taken: datetime, **more: Any) -> dict[str, Any]:
    return {
        "id": _id(name),
        "ownerId": OWNERS[account],
        "type": "IMAGE",
        "originalFileName": f"IMG_{name}.HEIC",
        "fileCreatedAt": taken.isoformat(),
        "fileModifiedAt": taken.isoformat(),
        "updatedAt": taken.isoformat(),
        "width": 4032,
        "height": 3024,
        "exifInfo": {"make": "Apple", "model": "iPhone"},
        **more,
    }


CATS = [_picture(f"cat-{n}", "primary", _FIRST + timedelta(days=30 * n)) for n in range(20)]
MIDDLE = CATS[10]["id"]
ODD_ONES = [
    _picture("cat-clip", "primary", _FIRST + timedelta(days=45), type="VIDEO"),
    _picture("cat-archived", "primary", _FIRST + timedelta(days=46), visibility="archive"),
    _picture("cat-hidden", "primary", _FIRST + timedelta(days=47), visibility="hidden"),
    _picture("cat-locked", "primary", _FIRST + timedelta(days=48), visibility="locked"),
    _picture("cat-trashed", "primary", _FIRST + timedelta(days=49), isTrashed=True),
    _picture("cat-ahead", "primary", _AHEAD),
]
PARTNERS = [_picture(f"their-cat-{n}", "partner", _FIRST + timedelta(days=9 * n)) for n in range(9)]


class _Immich:
    """WHY: the Immich HTTP boundary. Each key lists its own library, as the real search does:
    by type, by capture instant, newest first, in pages, never what is trashed or locked."""

    def __init__(self) -> None:
        self.listed: Counter[str] = Counter()
        self.wire = ImmichWire(self._answer)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        user = USERS[request.headers["x-api-key"]]
        path = request.url.path.removeprefix("/api")
        library = [p for p in (*CATS, *ODD_ONES, *PARTNERS) if p["ownerId"] == user]
        if path == "/users/me":
            return httpx.Response(200, json={"id": user, "email": f"{user}@x.test"})
        if path == "/api-keys/me":
            return httpx.Response(200, json={"permissions": ["all"]})
        if path == "/timeline/buckets":
            months = sorted({p["fileCreatedAt"][:7] for p in library})
            return httpx.Response(200, json=[{"timeBucket": f"{m}-01", "count": 1} for m in months])
        if path != "/search/metadata":
            return httpx.Response(200, json=[])
        query = json.loads(request.content)
        found = [p for p in library if self._matches(p, query)]
        found.sort(key=lambda p: p["fileCreatedAt"], reverse=True)
        page, size = query["page"], query["size"]
        items = found[(page - 1) * size : page * size]
        self.listed.update(p["id"] for p in items)
        more = str(page + 1) if page * size < len(found) else None
        return httpx.Response(200, json={"assets": {"items": items, "nextPage": more}})

    @staticmethod
    def _matches(picture: dict[str, Any], query: dict[str, Any]) -> bool:
        taken = datetime.fromisoformat(picture["fileCreatedAt"])
        return (
            query.get("type") in (None, picture["type"])
            and not picture.get("isTrashed")
            and picture.get("visibility") != "locked"
            and datetime.fromisoformat(query["takenAfter"]) <= taken
            and taken <= datetime.fromisoformat(query["takenBefore"])
        )


@pytest.fixture
def film(tmp_path: Path, lexicon: WordNetLexicon, monkeypatch: pytest.MonkeyPatch):
    """Run `generate --ask` up to the cut; what the cut was handed, and the server it read."""
    from immich_memories.cli import main

    everything = [*CATS, *ODD_ONES, *PARTNERS]
    bank_prepared(
        [
            (p["id"], datetime.fromisoformat(p["fileCreatedAt"]), "A black cat is sleeping")
            for p in everything
        ]
    )
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    immich = _Immich()
    real_client = httpx.AsyncClient
    # WHY: the Immich HTTP boundary; every request goes to the in-process server above.
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real_client(**{**kw, "transport": immich.wire.transport})
    )
    # WHY: the pinned WordNet corpus is a model download; this one holds the test's words.
    monkeypatch.setattr("immich_memories.cli._ask_generation.load_wordnet", lambda _path: lexicon)
    # WHY: the model server; its answers come from the one bank of model answers.
    monkeypatch.setattr(
        "immich_memories.cli._ask_generation.WireAsker", lambda *_a, **_k: QuestionAsker(ANSWERS)
    )
    handed: dict[str, Any] = {}

    def cut(**kwargs: Any):
        handed.update(kwargs)
        return tmp_path / "film.mp4", False, None

    # WHY: replaces the analysis and the render; the pictures the cut is handed are under test.
    monkeypatch.setattr("immich_memories.cli._pipeline_runner.run_pipeline_and_generate", cut)

    def run(*, household: bool, preview: tuple[str, ...] = ()):
        connection = immich_config()
        if not household:
            del connection["accounts"]
        llm = {"enabled": True, "base_url": "http://reader.invalid/v1", "model": "small-reader"}
        path = tmp_path / "config.yaml"
        path.write_text(
            yaml.safe_dump({"immich": connection, "tier": "full", "advanced": {"llm": llm}})
        )
        result = CliRunner().invoke(
            main,
            ["-c", str(path), "generate", "--ask", "our cat along the years"]
            + list(preview or ["--no-render"]),
        )
        assert result.exit_code == 0, result.output
        immich.wire.assert_clean()
        return handed, immich

    return run


def _names(assets) -> list[str]:
    names = {
        p["id"]: p["originalFileName"][4:].removesuffix(".HEIC")
        for p in (*CATS, *ODD_ONES, *PARTNERS)
    }
    return [names[asset.id] for asset in assets]


# As the three separate reads handed them over: oldest first, without what Immich does not list.
_FILMED = ["cat-0", "cat-1", "cat-archived", "cat-hidden"]
_FILMED += [*(f"cat-{n}" for n in range(2, 20)), "cat-ahead"]


def test_an_undated_request_reads_the_timeline_once_for_the_same_cut(film) -> None:
    handed, immich = film(household=False)

    # Three before: the check for unprepared pictures, the rule preview and the cut.
    assert immich.listed[MIDDLE] == 1
    assert _names(handed["photo_assets"]) == _FILMED
    assert _names(handed["assets"]) == ["cat-clip"]


def test_a_request_in_a_household_config_reads_it_once_for_the_same_cut(film) -> None:
    handed, immich = film(household=True)

    # Five before: whose picture is whose, read twice, then the same three.
    assert immich.listed[MIDDLE] == 1
    assert immich.listed[PARTNERS[4]["id"]] == 0
    assert _names(handed["photo_assets"]) == _FILMED
    assert _names(handed["assets"]) == ["cat-clip"]


def test_a_household_preview_reads_each_account_s_timeline_once(film, tmp_path: Path) -> None:
    trace = tmp_path / "ask.json"

    _handed, immich = film(
        household=True,
        preview=("--accounts", "primary,partner", "--dry-run", "--ask-trace", str(trace)),
    )

    # Four before for the primary's, three for the partner's.
    assert immich.listed[MIDDLE] == 1
    assert immich.listed[PARTNERS[4]["id"]] == 1
    # Everything Immich lists for its owner: 20 cats, the clip, archived, hidden, ahead, 9 theirs.
    assert json.loads(trace.read_text())["pool"]["pictures"] == 33


def test_the_next_request_reads_the_timeline_again(film) -> None:
    film(household=False)
    _handed, immich = film(household=False)

    assert immich.listed[MIDDLE] == 2
