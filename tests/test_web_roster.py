"""The people page answers the same registry `people scan` writes, through its own writer."""

from __future__ import annotations

from immich_memories.config.models.resources import ImmichConnection
from tests.web_api_fixtures import api_client, config_in


def test_people_are_added_given_roles_and_related_through_the_registry_s_writer(tmp_path):
    client = api_client(config_in(tmp_path))

    ana = client.post("/api/v1/roster", json={"name": "Ana"}).json()
    luc = client.post("/api/v1/roster", json={"name": "Luc"}).json()
    client.put(
        f"/api/v1/roster/{ana['person_id']}", json={"role": "partner", "notes": "Loves hikes"}
    )
    related = client.post(
        f"/api/v1/roster/{ana['person_id']}/relationships",
        json={"kind": "partner-of", "target_id": luc["person_id"]},
    ).json()
    roster = client.get("/api/v1/roster").json()

    by_name = {person["name"]: person for person in roster["people"]}
    assert by_name["Ana"]["role"] == "partner" and by_name["Ana"]["notes"] == "Loves hikes"
    assert any(link["target_id"] == luc["person_id"] for link in related["links"])
    assert by_name["Luc"]["links"], "the registry keeps the reciprocal"
    assert {"kind": "partner-of", "label": "partner of"} in roster["relationships"]
    removed = client.request(
        "DELETE",
        f"/api/v1/roster/{ana['person_id']}/relationships",
        json={"kind": "partner-of", "target_id": luc["person_id"]},
    ).json()
    assert not any(link["target_id"] == luc["person_id"] for link in removed["links"])
    assert client.post("/api/v1/roster", json={"name": "  "}).status_code == 422


def test_binding_an_alias_adds_the_account_s_id_and_keeps_the_person_s_facts(tmp_path):
    client = api_client(config_in(tmp_path))
    ana = client.post("/api/v1/roster", json={"name": "Ana"}).json()

    bound = client.post(
        f"/api/v1/roster/{ana['person_id']}/aliases",
        json={"account": "partner", "alias_id": "partner-face-1"},
    ).json()

    assert bound["aliases"]["partner"] == ["partner-face-1"]
    assert bound["name"] == "Ana"
    # Binding the same id to the same account again is a no-op, not an error.
    again = client.post(
        f"/api/v1/roster/{ana['person_id']}/aliases",
        json={"account": "partner", "alias_id": "partner-face-1"},
    )
    assert again.status_code == 200
    assert again.json()["aliases"]["partner"] == ["partner-face-1"]


def test_binding_an_id_already_bound_elsewhere_is_refused(tmp_path):
    client = api_client(config_in(tmp_path))
    ana = client.post("/api/v1/roster", json={"name": "Ana"}).json()
    luc = client.post("/api/v1/roster", json={"name": "Luc"}).json()
    client.post(
        f"/api/v1/roster/{ana['person_id']}/aliases",
        json={"account": "partner", "alias_id": "shared-id"},
    )

    conflict = client.post(
        f"/api/v1/roster/{luc['person_id']}/aliases",
        json={"account": "partner", "alias_id": "shared-id"},
    )

    assert conflict.status_code == 422


def test_groups_round_trip_through_the_roster_api(tmp_path):
    client = api_client(config_in(tmp_path))
    ana = client.post("/api/v1/roster", json={"name": "Ana"}).json()

    saved = client.post(
        "/api/v1/roster/groups",
        json={"label": "kids", "expression": f'"{ana["person_id"]}"'},
    )
    assert saved.status_code == 201
    assert saved.json() == {"label": "kids", "expression": f'"{ana["person_id"]}"'}

    listed = client.get("/api/v1/roster/groups").json()
    assert listed == [{"label": "kids", "expression": f'"{ana["person_id"]}"'}]

    duplicate = client.post(
        "/api/v1/roster/groups", json={"label": "kids", "expression": f'"{ana["person_id"]}"'}
    )
    assert duplicate.status_code == 422

    malformed = client.post("/api/v1/roster/groups", json={"label": "broken", "expression": "("})
    assert malformed.status_code == 422
    assert {g["label"] for g in client.get("/api/v1/roster/groups").json()} == {"kids"}

    removed = client.delete("/api/v1/roster/groups/kids")
    assert removed.status_code == 204
    assert client.get("/api/v1/roster/groups").json() == []

    assert client.delete("/api/v1/roster/groups/kids").status_code == 404


def test_accounts_lists_primary_then_every_configured_extra_account(tmp_path):
    config = config_in(tmp_path)
    config.immich.accounts = {
        "partner": ImmichConnection(url="https://partner.example", api_key="k"),
    }
    client = api_client(config)

    listed = client.get("/api/v1/accounts").json()

    assert listed == [
        {"name": "primary", "primary": True},
        {"name": "partner", "primary": False},
    ]


def _twin_registry(config):
    from immich_memories.db import open_store
    from immich_memories.people.transfer import import_document

    def person(index, name, other):
        return {
            "ids": [f"id-{index}"],
            "name": name,
            "inferred": {
                "counts_reliable": False,
                "evidence": {"count": 10},
                "links": [
                    {"kind": "twin", "with": f"id-{other}", "confidence": 0.9, "via": "birth"}
                ],
            },
        }

    import_document(
        open_store(config),
        {"version": 1, "people": [person(1, "Robin P", 2), person(2, "Remy P", 1)]},
        replace=True,
    )


def test_a_curation_flag_names_both_people_links_each_to_immich_and_carries_no_english_text(
    tmp_path,
):
    config = config_in(tmp_path)
    config.immich.url = "https://immich.example/"
    _twin_registry(config)

    [flag] = api_client(config).get("/api/v1/roster").json()["flags"]

    assert flag["kind"] == "twin"
    assert flag["names"] == ["Robin P", "Remy P"] and flag["person_ids"] == ["id-1", "id-2"]
    assert flag["person_urls"] == [
        "https://immich.example/people/id-1",
        "https://immich.example/people/id-2",
    ]
    assert "message" not in flag, "the client words the flag through the UI catalogue"


def test_keeping_a_flagged_pair_apart_through_the_roster_route_clears_the_flag(tmp_path):
    config = config_in(tmp_path)
    _twin_registry(config)
    client = api_client(config)
    [flag] = client.get("/api/v1/roster").json()["flags"]

    answered = client.post(
        "/api/v1/roster/flags/keep-apart",
        json={"kind": flag["kind"], "person_ids": flag["person_ids"]},
    )

    assert answered.status_code == 204
    assert client.get("/api/v1/roster").json()["flags"] == []
    assert (
        client.post(
            "/api/v1/roster/flags/keep-apart", json={"kind": "twin", "person_ids": ["x", "y"]}
        ).status_code
        == 404
    )


def test_an_answer_does_not_undo_a_relationship_saved_while_it_was_being_made(tmp_path):
    """The PUT used to read the person, then write their whole confirmed block: a relationship
    saved in between was lost. It now reads and writes under the registry lock."""
    import threading
    import time

    from immich_memories.db import open_store
    from immich_memories.people.companion import save_confirmed_relationship
    from immich_memories.people.registry_store import lock_registry, read_document, write_document

    config = config_in(tmp_path)
    client = api_client(config)
    ana = client.post("/api/v1/roster", json={"name": "Ana"}).json()["person_id"]
    luc = client.post("/api/v1/roster", json={"name": "Luc"}).json()["person_id"]
    store = open_store(config)
    holding, release = threading.Event(), threading.Event()

    def another_writer_in_flight():
        # WHY: stands in for a second browser tab or `people` CLI command whose transaction
        # is open when the PUT arrives; the PUT may only act once it commits.
        with store.begin() as connection:
            lock_registry(connection)
            holding.set()
            release.wait(timeout=10)
            document = read_document(connection)
            save_confirmed_relationship.__wrapped__(document, ana, "partner-of", luc)
            write_document(connection, document)

    writer = threading.Thread(target=another_writer_in_flight)
    writer.start()
    assert holding.wait(timeout=10)
    answered: list = []
    put = threading.Thread(
        target=lambda: answered.append(
            client.put(f"/api/v1/roster/{ana}", json={"role": "partner", "notes": "Loves hikes"})
        )
    )
    put.start()
    time.sleep(0.5)
    release.set()
    writer.join(timeout=10)
    put.join(timeout=10)

    assert answered[0].status_code == 200
    person = {p["name"]: p for p in client.get("/api/v1/roster").json()["people"]}["Ana"]
    assert person["notes"] == "Loves hikes"
    assert any(link["target_id"] == luc and link["decision"] for link in person["links"])


def test_the_roster_suggests_what_the_tree_implies_and_accepts_them_all(tmp_path):
    # #2795: a grandparent comes from two parent links, with the chain as its reason.
    client = api_client(config_in(tmp_path))
    gran, bob, riley = (
        client.post("/api/v1/roster", json={"name": name}).json()["person_id"]
        for name in ("Gran", "Bob", "Riley")
    )
    for parent, child in ((gran, bob), (bob, riley)):
        client.post(
            f"/api/v1/roster/{parent}/relationships",
            json={"kind": "parent-of", "target_id": child},
        )

    roster = {p["person_id"]: p for p in client.get("/api/v1/roster").json()["people"]}
    suggested = [link for link in roster[gran]["links"] if link["status"] == "suggested"]
    assert [(link["kind"], link["target_id"], link["via"]) for link in suggested] == [
        ("grandparent-of", riley, "parent of Bob, who is a parent of Riley")
    ]

    accepted = client.post(f"/api/v1/roster/{gran}/suggestions/accept").json()
    assert [link["status"] for link in accepted["links"] if link["kind"] == "grandparent-of"] == [
        "named"
    ]
    assert client.post("/api/v1/roster/nobody/suggestions/accept").status_code == 404


def test_the_family_tree_is_drawn_from_the_relationships_the_page_confirmed(tmp_path):
    client = api_client(config_in(tmp_path))
    ids = {
        name: client.post("/api/v1/roster", json={"name": name}).json()["person_id"]
        for name in ("Ana", "Luc", "Eli", "Zoe", "Max")
    }
    for who, kind, whom in (
        ("Ana", "partner-of", "Luc"),
        ("Ana", "parent-of", "Eli"),
        ("Luc", "parent-of", "Eli"),
        ("Ana", "parent-of", "Zoe"),
        ("Max", "friend-of", "Eli"),
    ):
        client.post(
            f"/api/v1/roster/{ids[who]}/relationships", json={"kind": kind, "target_id": ids[whom]}
        )

    tree = client.get("/api/v1/roster/tree").json()

    rows = {person["name"]: person["generation"] for person in tree["people"]}
    assert rows == {"Ana": 0, "Luc": 0, "Eli": 1, "Zoe": 1}
    assert tree["left_out"] == 1, "a friend is no family link"
    assert [sorted(couple) for couple in tree["couples"]] == [sorted([ids["Ana"], ids["Luc"]])]
    # Zoe's other parent is only implied, and he is her parent's partner: she stands under the
    # couple, her own leg the suggestion.
    assert {
        (tuple(f["parents"]), c["person_id"], c["suggested"])
        for f in tree["families"]
        for c in f["children"]
    } == {
        (tuple(sorted([ids["Ana"], ids["Luc"]])), ids["Eli"], False),
        (tuple(sorted([ids["Ana"], ids["Luc"]])), ids["Zoe"], True),
    }
    assert [f["lane"] for f in tree["families"]] == [0]
    # The suggestion is a dotted line to confirm, never part of the tree.
    assert tree["suggestions"] == [
        {"source": ids["Luc"], "kind": "parent-of", "target": ids["Zoe"]}
    ]


def test_an_empty_registry_draws_an_empty_family_tree(tmp_path):
    tree = api_client(config_in(tmp_path)).get("/api/v1/roster/tree").json()

    assert tree == {"people": [], "couples": [], "families": [], "suggestions": [], "left_out": 0}


def test_a_cross_site_roster_read_follows_no_faces_and_a_same_origin_one_does(tmp_path):
    from immich_memories.web.roster import face_follower

    client = api_client(config_in(tmp_path))
    client.post("/api/v1/roster", json={"name": "Ana"})
    followed = []
    client.app.dependency_overrides[face_follower] = lambda: lambda store: followed.append(store)

    other = client.get("/api/v1/roster", headers={"sec-fetch-site": "cross-site"})
    assert other.status_code == 200 and followed == []
    assert [p["name"] for p in other.json()["people"]] == ["Ana"]

    client.get("/api/v1/roster", headers={"sec-fetch-site": "same-origin"})
    assert len(followed) == 1
