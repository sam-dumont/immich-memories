"""A store person Immich's roster leaves out is looked up by name, once and only on an exact hit.

Immich 3.2 lists a person at `/people` only with a visible face on its owner's own timeline
pictures, so a person merged into one whose faces sit on a partner's pictures is missing
there. Every person and face here is invented.
"""

from __future__ import annotations

import httpx
import pytest

from immich_memories.api.immich import ImmichClient
from immich_memories.people.vanished_faces import faces_found_by_name, name_search
from tests.immich_fakes import ImmichWire, fake_immich_client

FACE = "6b1d2f3e-4a5b-4c6d-8e7f-9a0b1c2d3e4f"


def _document(*people: tuple[list[str], str]) -> dict:
    return {"version": 1, "people": [{"ids": ids, "name": name} for ids, name in people]}


def _search(*hits: tuple[str, str]):
    asked: list[str] = []

    def search(name: str) -> list[tuple[str, str]]:
        asked.append(name)
        return list(hits)

    return search, asked


def test_a_person_the_roster_leaves_out_is_found_by_the_one_exact_name():
    search, asked = _search(("alex-new", "ALEX"), ("al", "Alexandra"), ("b", "Alex Two"))

    found = faces_found_by_name(_document((["alex-gone"], "Alex")), {"kit": "Kit"}, search)

    assert found == {"alex-new": "ALEX"}
    assert asked == ["Alex"]


def test_an_empty_roster_still_finds_the_person():
    # Immich 3.2 lists nobody when every named face sits on a partner's pictures.
    search, _ = _search(("alex-new", "Alex"))

    assert faces_found_by_name(_document((["alex-gone"], "Alex")), {}, search) == {
        "alex-new": "Alex"
    }


@pytest.mark.parametrize(
    "hits",
    [
        pytest.param((), id="nobody"),
        pytest.param((("a", "Alex"), ("b", " alex ")), id="two-of-that-name"),
        pytest.param((("a", "Alexandra"),), id="a-longer-name"),
    ],
)
def test_anything_but_one_exact_name_finds_nothing(hits):
    search, _ = _search(*hits)

    assert faces_found_by_name(_document((["alex-gone"], "Alex")), {"kit": "Kit"}, search) == {}


@pytest.mark.parametrize(
    "roster",
    [
        pytest.param({"alex-gone": "Alex"}, id="face-still-listed"),
        pytest.param({"alex-new": "alex"}, id="roster-carries-the-name"),
    ],
)
def test_the_search_runs_only_when_the_roster_misses(roster):
    search, asked = _search(("alex-new", "Alex"))

    assert faces_found_by_name(_document((["alex-gone"], "Alex")), roster, search) == {}
    assert asked == []


def test_people_with_nothing_to_look_up_ask_nothing():
    search, asked = _search(("x", ""))
    document = _document(([], "Nobody"), (["kit-gone"], ""), (["manual:jo"], "Jo"))
    document["people"].append({"ids": {"partner": ["pat-face"]}, "name": "Pat"})

    assert faces_found_by_name(document, {"kit": "Kit"}, search) == {}
    assert asked == []


def test_a_failed_search_is_no_match():
    client = fake_immich_client()
    # WHY: the Immich client boundary; the search answers like a server refusing the key.
    client.search_people_by_name.side_effect = httpx.ConnectError("refused")

    assert name_search(client)("Alex") == []


@pytest.mark.asyncio
async def test_the_client_asks_immich_person_search_with_hidden_people():
    seen: list[httpx.QueryParams] = []

    def serve(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params)
        return httpx.Response(200, json=[{"id": FACE, "name": "Alex"}])

    # WHY: Immich's person search, refusing any request its OpenAPI spec refuses.
    wire = ImmichWire(serve)
    client = ImmichClient("https://immich.test", "key", api_version="v3")
    client._client = httpx.AsyncClient(base_url="https://immich.test", transport=wire.transport)
    async with client:
        people = await client.search_people_by_name("Alex")
    wire.assert_clean()

    assert [(p.id, p.name) for p in people] == [(FACE, "Alex")]
    assert dict(seen[0]) == {"name": "Alex", "withHidden": "true"}
