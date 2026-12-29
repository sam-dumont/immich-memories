"""Whose libraries a `generate` run reads, and which faces its people are (#1500).

`--accounts` names the Immich accounts a film reads; without it the primary reads alone,
as it always has. `--person` and `--people-expression` resolve through the people store
first (`analysis/sources/person_resolution.py`) and fall back to the Immich roster for anybody
the store does not hold, so a run without a people store matches exactly as before.
"""

from __future__ import annotations

import functools
import logging
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

import click

from immich_memories.analysis.sources.household import HouseholdWindows, source_accounts
from immich_memories.analysis.sources.person_presence import people_condition as flat_condition
from immich_memories.analysis.sources.person_resolution import (
    ResolvedPeople,
    StorePerson,
    UnknownPersonId,
    follow_vanished_faces,
    is_person_id,
    resolve_people,
    store_people,
)
from immich_memories.analysis.sources.window_context import resolve_named_expression
from immich_memories.api import immich as immich_api
from immich_memories.api.access_clients import AccessBoundClient
from immich_memories.api.accounts import AccountUnavailable, check_account_names
from immich_memories.api.native_sharing import NativePeople
from immich_memories.api.outage import OutageWatch
from immich_memories.api.person_expression import PersonExpression
from immich_memories.cli._helpers import print_error, print_success, print_warning
from immich_memories.config.models.resources import PRIMARY_ACCOUNT, ImmichConfig
from immich_memories.db import open_store
from immich_memories.operations.cut_progress import StageUpdate, announce_from_any_thread
from immich_memories.people.companion import load_document
from immich_memories.people.vanished_faces import (
    faces_found_by_name,
    heal_store,
    name_search,
    picture_counter,
)
from immich_memories.progress_text import Stage

if TYPE_CHECKING:
    from immich_memories.api.models import Person
    from immich_memories.api.person_scope import WindowSource
    from immich_memories.api.sync_client import SyncImmichClient
    from immich_memories.db import Store

logger = logging.getLogger(__name__)


def run_accounts(immich: ImmichConfig, names: Sequence[str]) -> tuple[str, ...]:
    """The accounts `--accounts` chose, checked against the config before any request.

    Empty, or the primary alone, is the one-account run every film has been: it reads
    through the primary client and its snapshots carry no account tags.
    """
    try:
        chosen = check_account_names(immich, names)
    except AccountUnavailable as error:
        raise click.BadParameter(str(error), param_hint="'--accounts'") from None
    return () if chosen in ((), (PRIMARY_ACCOUNT,)) else chosen


def refuse_household_scope(
    accounts: Sequence[str], *, from_album: str | None, memory_type: str | None
) -> None:
    """Albums and trips read the primary account; naming more accounts there is an error."""
    if accounts and (from_album or memory_type == "trip"):
        raise click.UsageError("--accounts reads date-range memories, not albums or trips")


def accounts_record(accounts: Sequence[str]) -> dict[str, list[str]]:
    """The run's accounts for its preset parameters; a one-account run records none."""
    return {"accounts": list(accounts)} if accounts else {}


def run_client(immich: ImmichConfig, accounts: Sequence[str]) -> SyncImmichClient:
    """The run's Immich client: the primary's, or one that reads each picture through its owner.

    A one-account run keeps the plain primary client it always had.
    """
    client = (
        AccessBoundClient(immich)
        if accounts or immich.native_sharing
        else immich_api.SyncImmichClient(
            base_url=immich.url, api_key=immich.api_key, api_version=immich.api_version
        )
    )
    try:
        client.require_read_permissions()
    except Exception:
        client.close()
        raise
    return client


def serve_one_run(
    client: SyncImmichClient, accounts: Sequence[str], *, store: Store | None = None
) -> None:
    """Set this client up for the one run it serves: each window read once, outages waited out,
    and the people store's repair saved for any face Immich changed.

    Every film starts here, also one that names nobody: its shots are read with everybody the
    store holds. An Immich that never answered at all still fails at once: that is a wrong address.
    """
    client.remember_windows()
    client.ride_out_outages(OutageWatch(stops_the_run=True, announce=_announce_wait))
    # Outside the try: a store that refuses to open or upgrade stops the film.
    store = store or open_store()
    try:
        _store_people(client, _native_people(client, accounts), accounts, store)
    except immich_api.ImmichStoppedAnswering:
        raise
    except Exception as error:  # noqa: BLE001 - the film goes on with the people as saved
        logger.warning(
            "Could not read Immich's people to follow changed faces (%s); "
            "this film uses the people as saved",
            type(error).__name__,
        )


def _announce_wait(waited: int, limit: int) -> None:
    announce_from_any_thread(
        StageUpdate(Stage.IMMICH_WAITING, params={"waited": waited, "limit": limit})
    )


def run_windows(client: SyncImmichClient, accounts: Sequence[str]) -> WindowSource:
    """The window reads discovery uses: the primary client, or every chosen account."""
    accounts = source_accounts(client, accounts)
    if not accounts:
        return client
    if not isinstance(client, AccessBoundClient):
        raise TypeError("a run that names accounts reads through an AccessBoundClient")
    return HouseholdWindows(client, accounts)


@dataclass(frozen=True)
class RunPeople:
    """The run's people as discovery asks for them: flat face ids, or one condition."""

    person_ids: list[str] = field(default_factory=list)
    condition: PersonExpression | None = None
    display_names: dict[str, str] = field(default_factory=dict)
    face_accounts: Mapping[str, str | frozenset[str]] = field(
        default_factory=lambda: MappingProxyType({})
    )


def resolve_run_people(
    client: SyncImmichClient,
    *,
    expression: PersonExpression | None,
    person_names: Sequence[str],
    person_match: str,
    accounts: Sequence[str],
    store: Store | None = None,
) -> RunPeople:
    """Resolve `--people-expression` or `--person` names to the faces they mean.

    Names the store holds become every alias the run's accounts can read. Anybody else
    is matched on the primary's roster exactly as before: exact names for an expression,
    the first case-insensitive match for `--person`, which exits when there is none. A
    `--person` run whose every name is one face keeps the flat id list it always used.
    """
    native = _native_people(client, accounts)
    if expression is None and not person_names:
        return RunPeople()
    held, lost, roster = _store_people(client, native, accounts, store or open_store())
    _refuse_lost(expression.leaf_values if expression else person_names, lost)
    try:
        if expression is not None:
            resolved = resolve_people(
                expression,
                held,
                lambda name: resolve_named_expression(
                    PersonExpression("person", value=name), roster()
                ),
                accounts=accounts,
                native=native,
                roster_ids=lambda: {person.id for person in roster()},
            )
            _warn_merged(resolved)
            return RunPeople(
                condition=resolved.condition,
                display_names=_display_names(expression, held, roster),
                face_accounts=resolved.face_accounts,
            )
        return _flat_people(client, held, person_names, person_match, accounts, roster, native)
    except UnknownPersonId as error:
        raise click.UsageError(
            f"No person with id {error} in the people store or the Immich library"
        ) from None


def _native_people(client: SyncImmichClient, accounts: Sequence[str]) -> NativePeople | None:
    return client.native_people(accounts) if isinstance(client, AccessBoundClient) else None


def _store_people(
    client: SyncImmichClient, native: NativePeople | None, accounts: Sequence[str], store: Store
) -> tuple[Sequence[StorePerson], Sequence[StorePerson], Callable[[], Sequence[Person]]]:
    """The store's people with every changed face repaired, those whose faces are lost, and the
    primary roster, read once and only when somebody needs it: a store face to check, or a name."""
    roster = functools.cache(
        lambda: native.roster if native is not None else client.get_all_people(with_hidden=True)
    )
    held = store_people(load_document(store))
    primary = _primary_faces(held, accounts, native, roster)
    if primary is None:
        return held, (), roster
    reader = native.opened[PRIMARY_ACCOUNT].client if native is not None else client
    primary |= faces_found_by_name(load_document(store), primary, name_search(reader))
    return *_live_faces(store, primary, picture_counter(reader)), roster


def _primary_faces(
    held: Sequence[StorePerson],
    accounts: Sequence[str],
    native: NativePeople | None,
    roster: Callable[[], Sequence[Person]],
) -> dict[str, str] | None:
    """The primary roster (face id -> name) when the run reads the primary and the store
    binds anybody there; None otherwise. Native sharing checks each face it left out by id."""
    if accounts and PRIMARY_ACCOUNT not in accounts:
        return None
    faces = [a.face_id for p in held for a in p.aliases if a.account == PRIMARY_ACCOUNT]
    if not faces:
        return None
    if native is not None:
        return native.primary_faces(faces)
    return {person.id: person.name for person in roster()}


def _live_faces(
    store: Store, primary: Mapping[str, str], count: Callable[[str], int]
) -> tuple[tuple[StorePerson, ...], tuple[StorePerson, ...]]:
    """Save the store's repair for any face Immich merged, emptied or removed, then follow
    the rest.

    Returns the people to resolve and those whose faces are gone with no single name to follow.
    """
    healed = heal_store(store, primary, count)
    for name in (*healed.folded, *healed.relinked):
        print_warning(
            f"{name}'s face changed in Immich (merged, re-clustered or deleted there); "
            f"the people store now follows the face Immich calls {name}."
        )
    faces = follow_vanished_faces(store_people(load_document(store)), primary)
    for person, _face in faces.followed:
        print_warning(
            f"{person.name}'s face in the people store is gone from Immich; this run uses "
            f"the face Immich now calls {person.name}."
        )
    return faces.people, faces.lost


def _refuse_lost(leaves: Sequence[str], lost: Sequence[StorePerson]) -> None:
    """Stop before any fetch when the run asks for someone whose every face is gone."""
    asked = {leaf.strip().casefold() for leaf in leaves}
    for person in lost:
        if asked & {person.name.strip().casefold(), person.person_id.casefold()}:
            raise click.UsageError(
                f"{person.name}'s face in the people store is gone from Immich (merged, "
                f"re-clustered or deleted there), and no single Immich person carries that "
                f"name. Give exactly one person that name in Immich: the next film, or "
                f"opening the People page, follows it."
            )


def _display_names(
    expression: PersonExpression,
    held: Sequence[StorePerson],
    roster: Callable[[], Sequence[Person]],
) -> dict[str, str]:
    names = {
        identity: person.name
        for person in held
        for identity in (person.person_id, *(alias.face_id for alias in person.aliases))
    }
    displayed = {}
    for leaf in expression.leaf_values:
        if leaf in names:
            name = names[leaf]
        elif is_person_id(leaf):
            name = next((person.name for person in roster() if person.id == leaf), "")
        else:
            name = leaf
        displayed[leaf] = name.strip()
    return displayed


def _flat_people(
    client: SyncImmichClient,
    held: Sequence[StorePerson],
    person_names: Sequence[str],
    person_match: str,
    accounts: Sequence[str],
    roster: Callable[[], Sequence[Person]],
    native: NativePeople | None,
) -> RunPeople:
    match: Literal["and", "or"] = "or" if person_match == "or" else "and"
    named = flat_condition(person_names, match, None)
    assert named is not None
    from_roster: set[str] = set()

    def roster_match(name: str) -> PersonExpression:
        from_roster.add(name)
        if native is not None:
            found = next(
                (person for person in roster() if person.name.casefold() == name.casefold()), None
            )
            if found is None:
                raise ValueError(f"Person not found: {name}")
            print_success(f"Found person: {found.name}")
            return PersonExpression("person", value=found.id)
        return _first_named(client, name)

    resolved = resolve_people(
        named,
        held,
        roster_match,
        accounts=accounts,
        native=native,
        roster_ids=lambda: {person.id for person in roster()},
    )
    _warn_merged(resolved)
    for name in dict.fromkeys(person_names):
        if name not in from_roster:
            print_success(f"Found person: {name}")
    # One part per distinct name: the name's own face, or an OR over its aliases.
    parts = (resolved.condition,) if named.kind == "person" else resolved.condition.children
    if all(part.kind == "person" and part.value for part in parts):
        ids = [str(part.value) for part in parts]
        return RunPeople(
            person_ids=ids,
            display_names=_display_names(named, held, roster),
            face_accounts=resolved.face_accounts,
        )
    return RunPeople(
        condition=resolved.condition,
        display_names=_display_names(named, held, roster),
        face_accounts=resolved.face_accounts,
    )


def _warn_merged(resolved: ResolvedPeople) -> None:
    """Say which store people one name picked, and how to pick one of them instead."""
    for leaf, people in resolved.merged:
        lines = [f"{leaf!r} is {len(people)} people in the people store; the film looks for all:"]
        lines += [f"  {person.name} (id {person.person_id}; {_faces(person)})" for person in people]
        lines.append("Use --person <id> to choose one.")
        print_warning("\n".join(lines))


def _faces(person: StorePerson) -> str:
    by_account: dict[str, list[str]] = {}
    for alias in person.aliases:
        by_account.setdefault(alias.account, []).append(alias.face_id)
    return "; ".join(f"{account}: {', '.join(faces)}" for account, faces in by_account.items())


def _first_named(client: SyncImmichClient, name: str) -> PersonExpression:
    found = client.get_person_by_name(name)
    if found is None:
        print_error(f"Person not found: {name}")
        sys.exit(1)
    print_success(f"Found person: {found.name}")
    return PersonExpression("person", value=found.id)
