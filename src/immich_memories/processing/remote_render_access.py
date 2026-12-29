"""Transport only the account routes and credentials needed by the selected cut."""

from collections.abc import Iterable

from immich_memories.api.access_clients import AccessBoundClient, AccessRoutes
from immich_memories.config.models.resources import PRIMARY_ACCOUNT
from immich_memories.processing.live_material import LiveRenderMaterial


def render_access(params, clips: list[dict], extras: Iterable[str] = ()) -> dict:
    """`extras` are the pictures of the film's effects that the cut doesn't have."""
    client = params.client
    table = client.routes if isinstance(client, AccessBoundClient) else AccessRoutes()
    routes: dict[str, str] = {
        asset_id: account
        for asset_id in extras
        if (account := table.account_of(asset_id)) is not None
    }
    for source, chosen in zip(params.clips, clips, strict=True):
        owner = source.asset.access_accounts[0] if source.asset.access_accounts else None
        for asset_id in _source_ids(source.asset, chosen):
            account = table.account_of(asset_id) or owner
            if account is not None:
                routes[asset_id] = account
    immich = params.config.immich
    accounts = {}
    for name in sorted(set(routes.values()) - {PRIMARY_ACCOUNT}):
        connection = immich.accounts.get(name)
        if connection is None:
            raise ValueError(f"Render account {name!r} is not configured")
        if connection.url.rstrip("/") != immich.url.rstrip("/"):
            raise ValueError("Render worker accounts must use the configured Immich server")
        accounts[name] = {
            "api_key": connection.api_key,
            "api_version": connection.api_version.value,
        }
    return {
        "immich": {
            "url": immich.url,
            "api_key": immich.api_key,
            "api_version": immich.api_version.value,
            "accounts": accounts,
        },
        "asset_accounts": routes,
    }


def _source_ids(asset, chosen: dict) -> list[str]:
    ids = [asset.id]
    if asset.live_photo_video_id:
        ids.append(asset.live_photo_video_id)
    if chosen["live"] is not None:
        material = LiveRenderMaterial.from_dict(chosen["live"]["material"])
        ids.extend([*material.still_ids, *material.video_ids])
    return ids
