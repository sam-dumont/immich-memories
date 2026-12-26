"""Open the Immich accounts a run selects, each one checked against `/users/me` first.

The primary account (`immich.url` / `immich.api_key`) is selected as `primary`; extra
accounts by their name under `immich.accounts`. Nothing is opened that was not selected:
configuring a second account never adds its library to a film.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import httpx

from immich_memories.api.compatibility import ResolvedApiVersion, UnsupportedImmichVersion
from immich_memories.api.immich import ImmichAPIError, ImmichAuthError
from immich_memories.api.models import UserInfo
from immich_memories.api.outage import OutageWatch
from immich_memories.api.permissions import MissingReadPermissions
from immich_memories.api.sync_client import SyncImmichClient
from immich_memories.config.models.resources import PRIMARY_ACCOUNT, ImmichConfig, ImmichConnection
from immich_memories.security import sanitize_error_message


class AccountUnavailable(RuntimeError):
    """A selected account is unknown, unreachable, or refused its key. The message names it."""


@dataclass(frozen=True)
class OpenAccount:
    """A verified client for one account; the caller closes `client`."""

    name: str
    client: SyncImmichClient
    user: UserInfo
    api_version: ResolvedApiVersion


def _connection(immich: ImmichConfig, name: str) -> ImmichConnection:
    if name == PRIMARY_ACCOUNT:
        return immich
    if name in immich.accounts:
        return immich.accounts[name]
    known = ", ".join([PRIMARY_ACCOUNT, *sorted(immich.accounts)])
    raise AccountUnavailable(f"Immich account {name!r} is not configured (configured: {known})")


def _open(name: str, connection: ImmichConnection, outage_watch: OutageWatch | None) -> OpenAccount:
    if not connection.url or not connection.api_key:
        raise AccountUnavailable(f"Immich account {name!r} needs both a url and an api_key")
    client = SyncImmichClient(
        base_url=connection.url, api_key=connection.api_key, api_version=connection.api_version
    )
    if outage_watch is not None:
        client.ride_out_outages(outage_watch)
    try:
        version = client.get_api_version()
        client.require_read_permissions()
        user = client.get_current_user()
    except (
        ImmichAPIError,
        MissingReadPermissions,
        UnsupportedImmichVersion,
        httpx.HTTPError,
        OSError,
    ) as error:
        client.close()
        reason = "rejected its API key" if isinstance(error, ImmichAuthError) else "failed"
        detail = sanitize_error_message(str(error)).replace(connection.api_key, "***")
        raise AccountUnavailable(f"Immich account {name!r} {reason}: {detail}") from None
    return OpenAccount(name=name, client=client, user=user, api_version=version)


def check_account_names(immich: ImmichConfig, selected: Iterable[str]) -> tuple[str, ...]:
    """The selected names, deduplicated in order, once every one is configured.

    Touches no network: raises `AccountUnavailable` naming the first unknown account.
    """
    names = tuple(dict.fromkeys(selected))
    for name in names:
        _connection(immich, name)
    return names


def open_accounts(
    immich: ImmichConfig, selected: Iterable[str], *, outage_watch: OutageWatch | None = None
) -> dict[str, OpenAccount]:
    """One verified client per selected account name, in selection order.

    Every name is resolved before any request, so an unknown name fails without touching
    the network. Each key proves its required read rights before `/users/me`; on the first account that cannot
    be opened, the ones already open are closed and `AccountUnavailable` names the account.
    Error text never holds an API key. A run passes its ``outage_watch``, so an account first
    opened while Immich restarts waits for it like every other request.
    """
    wanted = {name: _connection(immich, name) for name in dict.fromkeys(selected)}
    opened: dict[str, OpenAccount] = {}
    try:
        for name, connection in wanted.items():
            opened[name] = _open(name, connection, outage_watch)
    except AccountUnavailable:
        for account in opened.values():
            account.client.close()
        raise
    return opened
