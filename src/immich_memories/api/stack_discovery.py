"""GET /stacks, once per account per run, read into one member -> primary map.

`stack.read` is optional (`docs/run/docker.md`): a key without it, or a server
too old to have stacks at all, answers 403 or 404. Either way the run goes on
exactly as it did before Immich 3.3 -- no stack folding -- with one info line
per account rather than a failed run over an optional read.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from immich_memories.api.accounts import OpenAccount
from immich_memories.api.immich import ImmichAPIError

logger = logging.getLogger(__name__)


def discover_stack_map(opened: Mapping[str, OpenAccount]) -> dict[str, str]:
    """Every opened account's stacks, folded into one member id -> primary id map."""
    stack_of: dict[str, str] = {}
    for name, account in opened.items():
        stack_of.update(account_stack_map(account.client, name))
    return stack_of


def account_stack_map(client: object, name: str) -> dict[str, str]:
    """One account's stacks as member id -> primary id; empty when it cannot read them.

    A client with no stack read at all (a test double of an older client) folds nothing.
    """
    read = getattr(client, "get_stacks", None)
    if not callable(read):
        return {}
    try:
        stacks = read()
    except ImmichAPIError as error:
        # 403 is a key without the optional stack.read, 404 a server older than stacks: both
        # are a choice, not a fault, so they don't get a warning on every run.
        optional = error.status_code in (403, 404)
        logger.log(
            logging.INFO if optional else logging.WARNING,
            "Could not read stacks for account %r (%s); stack folding is skipped for it. "
            "Add stack.read to the key, or ignore this on a pre-3.3 server.",
            name,
            error,
        )
        return {}
    return {
        member.id: stack.primary_asset_id
        for stack in stacks
        for member in stack.assets
        if member.id != stack.primary_asset_id
    }
