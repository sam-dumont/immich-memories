"""The people registry, read and answered from the browser: the one `people scan` writes."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from immich_memories.api.person_expression import PersonExpression
from immich_memories.config.loader import Config
from immich_memories.config.models.resources import PRIMARY_ACCOUNT
from immich_memories.db import Store, open_store
from immich_memories.people import family_tree as tree_reading
from immich_memories.people.companion import load_document
from immich_memories.people.editor import (
    RELINK,
    ROLE_SUGGESTIONS,
    PersonView,
    accept_suggestions,
    add_person,
    add_relationship,
    answer_person,
    bind_person_alias,
    curation_flags,
    decline_person_alias,
    keep_apart,
    load_people,
    remove_relationship,
    unbind_person_alias,
)
from immich_memories.people.groups import add_group, list_groups, remove_group
from immich_memories.people.relationships import RELATIONSHIP_CHOICES
from immich_memories.people.vanished_faces import heal_store, picture_counter
from immich_memories.web.dependencies import current_config
from immich_memories.web.schemas import (
    FamilyTree,
    RosterPerson,
    TreeChild,
    TreeFamily,
    TreePerson,
    TreeSuggestion,
)

router = APIRouter(prefix="/api/v1/roster", tags=["people"])
logger = logging.getLogger(__name__)


def people_store(config: Annotated[Config, Depends(current_config)]) -> Store:
    """The store holding the people registry this server reads, the one the CLI writes."""
    return open_store(config)


def face_follower(config: Annotated[Config, Depends(current_config)]) -> Callable[[Store], None]:
    """Follow any person whose Immich face changed (`people.vanished_faces`), in one read.

    The People page runs it before it lists anyone, so a face Immich merged away needs no
    rescan. One quick first contact decides: a server that is down costs the page a refused
    connection, not the client's whole read backoff, and the page still opens as saved.
    """

    def follow(store: Store) -> None:
        immich = config.immich
        if not (immich.url and immich.api_key):
            return
        from immich_memories.api.sync_client import SyncImmichClient

        try:
            with SyncImmichClient(
                base_url=immich.url, api_key=immich.api_key, api_version=immich.api_version
            ) as client:
                client.get_api_version(retry=False)
                roster = {p.id: p.name for p in client.get_all_people(with_hidden=True)}
                heal_store(store, roster, picture_counter(client))
        except Exception as error:  # noqa: BLE001 - the page opens as saved whatever Immich says
            logger.warning(
                "Could not read Immich's people to follow changed faces (%s); "
                "showing the people as saved",
                type(error).__name__,
            )

    return follow


class RosterFlag(BaseModel):
    kind: str
    names: list[str]
    person_ids: list[str]
    # Where each person opens in Immich, in the same order; None without a server URL.
    person_urls: list[str | None]


class FlagAnswer(BaseModel):
    kind: str
    person_ids: tuple[str, str]


class Choice(BaseModel):
    kind: str
    label: str


class Roster(BaseModel):
    people: list[RosterPerson]
    flags: list[RosterFlag]
    relationships: list[Choice]
    roles: list[str]


class LinkAnswer(BaseModel):
    kind: str
    target_id: str
    decision: Literal["confirmed", "rejected"] | None


class PersonAnswers(BaseModel):
    role: str | None = None
    notes: str | None = None
    links: list[LinkAnswer] = []


class NewPerson(BaseModel):
    name: str


class Relationship(BaseModel):
    kind: str
    target_id: str


class AliasBind(BaseModel):
    account: str
    alias_id: str


class SavedGroupView(BaseModel):
    label: str
    # The grammar --people-expression takes, re-parseable as typed: e.g. ("id-a" OR "id-b").
    expression: str


class NewGroup(BaseModel):
    label: str
    expression: str


def _shown(person: PersonView, config: Config) -> RosterPerson:
    urls = {
        alias: _alias_url(config, account, alias)
        for account, ids in person.aliases.items()
        for alias in ids
    }
    return RosterPerson.model_validate({**asdict(person), "alias_urls": urls})


def _alias_url(config: Config, account: str, alias_id: str) -> str | None:
    """Where an account's person opens: the address links use, or that account's own server."""
    if account == PRIMARY_ACCOUNT:
        return config.immich.person_url(alias_id)
    connection = config.immich.accounts.get(account)
    if connection is None or not connection.url:
        return None
    same_server = connection.url.rstrip("/") == config.immich.url.rstrip("/")
    base = config.immich.link_base if same_server else connection.url.rstrip("/")
    return f"{base}/people/{alias_id}"


@router.get("", response_model=Roster)
def roster(
    request: Request,
    store: Annotated[Store, Depends(people_store)],
    config: Annotated[Config, Depends(current_config)],
    follow_faces: Annotated[Callable[[Store], None], Depends(face_follower)],
) -> Roster:
    """Everyone in the people registry, inner circle first, with what needs curating.

    A person whose face Immich merged away is followed to their new one first, and saved.
    A request another site sent gets the roster as saved: no Immich call, no write.
    """
    from immich_memories.web.request_origin import cross_site_request

    if not cross_site_request(dict(request.headers), config):
        follow_faces(store)
    people = load_people(store)
    return Roster(
        people=[_shown(person, config) for person in people],
        flags=[
            RosterFlag(
                **asdict(flag),
                # A retired face has no page in Immich to open.
                person_urls=[
                    "" if flag.kind == RELINK else config.immich.person_url(pid)
                    for pid in flag.person_ids
                ],
            )
            for flag in curation_flags(people)
        ],
        relationships=[Choice(kind=c.kind, label=c.label) for c in RELATIONSHIP_CHOICES],
        roles=list(ROLE_SUGGESTIONS),
    )


@router.get("/tree", response_model=FamilyTree)
def tree(store: Annotated[Store, Depends(people_store)]) -> FamilyTree:
    """The family tree the confirmed relationships draw, laid out row by row.

    Parents, children, partners and siblings draw it; everyone else is counted in `left_out`.
    The page draws it from this, in the browser; nothing about it leaves the app's server.
    """
    return _tree_view(tree_reading.family_tree(load_document(store)))


def _tree_view(tree: tree_reading.FamilyTree) -> FamilyTree:
    return FamilyTree(
        people=[
            TreePerson(
                person_id=p.person_id,
                name=p.name,
                birth_year=p.birth_year,
                generation=p.generation,
                x=p.x,
                owner=p.owner,
            )
            for p in tree.people
        ],
        couples=list(tree.couples),
        families=[
            TreeFamily(
                parents=list(f.parents),
                children=[
                    TreeChild(
                        person_id=c.person_id,
                        through_sibling=c.through_sibling,
                        suggested=c.suggested,
                    )
                    for c in f.children
                ],
                lane=f.lane,
                knot=f.knot,
            )
            for f in tree.families
        ],
        suggestions=[
            TreeSuggestion(source=s.source, kind=s.kind, target=s.target) for s in tree.suggestions
        ],
        left_out=tree.left_out,
    )


@router.post("/flags/keep-apart", status_code=204)
def keep_flag_apart(answer: FlagAnswer, store: Annotated[Store, Depends(people_store)]) -> None:
    """Answer a curation flag "keep apart": the pair stops being flagged."""
    try:
        keep_apart(store, answer.kind, *answer.person_ids)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error


@router.put("/{person_id}", response_model=RosterPerson)
def answer(
    person_id: str,
    answers: PersonAnswers,
    store: Annotated[Store, Depends(people_store)],
    config: Annotated[Config, Depends(current_config)],
) -> RosterPerson:
    """Keep this person's role, notes and answers to the graph's guesses."""
    saved = answer_person(
        store,
        person_id,
        role=answers.role,
        notes=answers.notes,
        decisions={(a.kind, a.target_id): a.decision for a in answers.links},
    )
    if saved is None:
        raise HTTPException(404, "Nobody with that id is in the people registry.")
    return _shown(saved, config)


@router.post("", response_model=RosterPerson, status_code=201)
def add(
    new: NewPerson,
    store: Annotated[Store, Depends(people_store)],
    config: Annotated[Config, Depends(current_config)],
) -> RosterPerson:
    """Add someone Immich has not tagged, or who is never on camera."""
    try:
        person_id = add_person(store, new.name)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    person = next(p for p in load_people(store) if p.person_id == person_id)
    return _shown(person, config)


@router.post("/{person_id}/relationships", response_model=RosterPerson)
def relate(
    person_id: str,
    relationship: Relationship,
    store: Annotated[Store, Depends(people_store)],
    config: Annotated[Config, Depends(current_config)],
) -> RosterPerson:
    """Record one relationship; the registry keeps its reciprocal."""
    try:
        add_relationship(store, person_id, relationship.kind, relationship.target_id)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    person = next(p for p in load_people(store) if p.person_id == person_id)
    return _shown(person, config)


@router.post("/{person_id}/suggestions/accept", response_model=RosterPerson)
def accept_all(
    person_id: str,
    store: Annotated[Store, Depends(people_store)],
    config: Annotated[Config, Depends(current_config)],
) -> RosterPerson:
    """Record every relationship the family tree suggests for this person, reciprocals too."""
    person = accept_suggestions(store, person_id)
    if person is None:
        raise HTTPException(404, "Nobody with that id is in the people registry.")
    return _shown(person, config)


@router.delete("/{person_id}/relationships", response_model=RosterPerson)
def unrelate(
    person_id: str,
    relationship: Relationship,
    store: Annotated[Store, Depends(people_store)],
    config: Annotated[Config, Depends(current_config)],
) -> RosterPerson:
    """Remove a relationship somebody recorded, and its reciprocal."""
    if not any(p.person_id == person_id for p in load_people(store)):
        raise HTTPException(404, "Nobody with that id is in the people registry.")
    remove_relationship(store, person_id, relationship.kind, relationship.target_id)
    person = next(p for p in load_people(store) if p.person_id == person_id)
    return _shown(person, config)


@router.post("/{person_id}/aliases", response_model=RosterPerson)
def bind_alias_route(
    person_id: str,
    bind: AliasBind,
    store: Annotated[Store, Depends(people_store)],
    config: Annotated[Config, Depends(current_config)],
) -> RosterPerson:
    """Declare that `bind.alias_id`, as `bind.account` reads it, is this person.

    The account has to be `primary` or a name under `immich.accounts` (`people bind`'s own
    rule); an id already bound to somebody else is refused, an id this person already has
    for this account is a no-op. Name, birth date and confirmations are untouched.
    """
    try:
        bind_person_alias(store, person_id, bind.account, bind.alias_id)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    person = next((p for p in load_people(store) if p.person_id == person_id), None)
    if person is None:
        raise HTTPException(404, "Nobody with that id is in the people registry.")
    return _shown(person, config)


def _alias_answer(
    answered: Callable[[Store, str, str, str], None],
    person_id: str,
    bind: AliasBind,
    store: Store,
    config: Config,
) -> RosterPerson:
    try:
        answered(store, person_id, bind.account, bind.alias_id)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    person = next((p for p in load_people(store) if p.person_id == person_id), None)
    if person is None:
        raise HTTPException(404, "Nobody with that id is in the people registry.")
    return _shown(person, config)


@router.delete("/{person_id}/aliases", response_model=RosterPerson)
def unbind_alias_route(
    person_id: str,
    bind: AliasBind,
    store: Annotated[Store, Depends(people_store)],
    config: Annotated[Config, Depends(current_config)],
) -> RosterPerson:
    """Unlink another account's person from this one. The person and their answers stay."""
    return _alias_answer(unbind_person_alias, person_id, bind, store, config)


@router.post("/{person_id}/aliases/declined", response_model=RosterPerson)
def decline_alias_route(
    person_id: str,
    bind: AliasBind,
    store: Annotated[Store, Depends(people_store)],
    config: Annotated[Config, Depends(current_config)],
) -> RosterPerson:
    """Say that another account's person is not this one; it is never suggested again."""
    return _alias_answer(decline_person_alias, person_id, bind, store, config)


@router.get("/groups", response_model=list[SavedGroupView])
def groups(store: Annotated[Store, Depends(people_store)]) -> list[SavedGroupView]:
    """Every saved group, in the order they were added — the labels `--group` takes."""
    return [
        SavedGroupView(label=saved.label, expression=saved.expression.display_label)
        for saved in list_groups(store)
    ]


@router.post("/groups", response_model=SavedGroupView, status_code=201)
def add_group_route(
    new: NewGroup, store: Annotated[Store, Depends(people_store)]
) -> SavedGroupView:
    """Save a group. EXPRESSION is the --people-expression grammar over canonical person ids.

    Parsed and size-checked first: a malformed expression saves nothing.
    """
    try:
        parsed = PersonExpression.parse(new.expression)
        add_group(store, new.label, parsed)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return SavedGroupView(label=new.label, expression=parsed.display_label)


@router.delete("/groups/{label}", status_code=204)
def remove_group_route(label: str, store: Annotated[Store, Depends(people_store)]) -> None:
    """Remove a saved group. Never touches the people it named."""
    try:
        remove_group(store, label)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error
