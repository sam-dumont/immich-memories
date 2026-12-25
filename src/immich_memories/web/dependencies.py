"""Request-scoped inputs, overridable in tests through FastAPI's dependency overrides."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Header

from immich_memories.cache.thumbnail_cache import ThumbnailCache
from immich_memories.config import get_config
from immich_memories.config.loader import Config
from immich_memories.web.answer_cache import AnswerCache, answer_cache

# (asset_id or person_id, owning account) -> bytes; the account comes from an `AssetScope`
# or `PersonScope` check, never guessed, so a fetch never reaches past its account's key.
PreviewFetcher = Callable[[str, str], bytes | None]
AssetScope = Callable[[str], str | None]
PersonScope = Callable[[str], str | None]
# A person id -> every face id the people store binds to that person, the given id first.
PersonFaces = Callable[[str], list[str]]


@dataclass(frozen=True)
class Playback:
    """Immich's answer to one playback request, passed through to the browser."""

    status: int
    headers: dict[str, str]
    chunks: Iterator[bytes]


PlaybackOpener = Callable[[str, str, str | None], Playback | None]

# What a <video> element needs to seek and size the stream; nothing else of Immich's leaks out.
_PASSED_HEADERS = ("content-type", "content-length", "content-range", "last-modified", "etag")


def current_config() -> Config:
    return get_config()


@lru_cache(maxsize=4)
def _open_cache(directory: Path, max_size_mb: float, namespace: str) -> ThumbnailCache:
    return ThumbnailCache(cache_dir=directory, max_size_mb=max_size_mb, namespace=namespace)


def thumbnail_cache(config: Annotated[Config, Depends(current_config)]) -> ThumbnailCache:
    """Share thumbnails only between requests with the same configured account set.

    A request that began before an account was removed may finish afterward. Its late
    writes keep the old namespace, so the current account set can never read them.
    """
    from immich_memories.web.media_scope import account_set_signature

    return _open_cache(
        config.cache.cache_path / "thumbnails",
        config.cache.thumbnail_cache_max_size_mb,
        account_set_signature(config.immich),
    )


def immich_preview(config: Annotated[Config, Depends(current_config)]) -> PreviewFetcher:
    """Fetch an asset's preview from its owning account, so the API key never reaches a browser."""

    def fetch(asset_id: str, account: str) -> bytes | None:
        from immich_memories.api.sync_client import SyncImmichClient
        from immich_memories.web.media_scope import connection_for

        connection = connection_for(config.immich, account)
        if not connection.url or not connection.api_key:
            return None
        try:
            with SyncImmichClient(base_url=connection.url, api_key=connection.api_key) as client:
                # A picture edited in Immich's own editor shows that edit here too: the
                # reviewer must see what the film will render (#2114).
                edited = client.get_asset(asset_id).is_edited
                return client.get_asset_thumbnail(asset_id, size="preview", edited=edited)
        except Exception:  # noqa: BLE001 - an unreachable picture is a placeholder, not a 500
            return None

    return fetch


def immich_playback(config: Annotated[Config, Depends(current_config)]) -> PlaybackOpener:
    """Stream an asset's playback rendition from its owning account, the browser's byte range forwarded."""

    def open_playback(asset_id: str, account: str, byte_range: str | None) -> Playback | None:
        import httpx

        from immich_memories.web.media_scope import connection_for

        connection = connection_for(config.immich, account)
        if not connection.url or not connection.api_key:
            return None
        client = httpx.Client(base_url=connection.url.rstrip("/"), timeout=30.0)
        headers = {"x-api-key": connection.api_key} | ({"range": byte_range} if byte_range else {})
        try:
            request = client.build_request(
                "GET", f"/api/assets/{asset_id}/video/playback", headers=headers
            )
            response = client.send(request, stream=True)
        except httpx.HTTPError:
            client.close()
            return None
        if response.status_code not in (200, 206):
            response.close()
            client.close()
            return None

        def chunks() -> Iterator[bytes]:
            try:
                yield from response.iter_bytes(64 * 1024)
            finally:
                response.close()
                client.close()

        kept = {
            name: response.headers[name] for name in _PASSED_HEADERS if name in response.headers
        }
        return Playback(status=response.status_code, headers=kept, chunks=chunks())

    return open_playback


def asset_scope(config: Annotated[Config, Depends(current_config)]) -> AssetScope:
    """The configured account that may read an asset id, checked before any cache read."""
    from immich_memories.web.media_scope import account_for_asset

    return lambda asset_id: account_for_asset(config.immich, asset_id)


def person_scope(config: Annotated[Config, Depends(current_config)]) -> PersonScope:
    """The configured account that may read a person id, checked before any cache read."""
    from immich_memories.web.media_scope import account_for_person

    return lambda person_id: account_for_person(config.immich, person_id)


def person_faces(config: Annotated[Config, Depends(current_config)]) -> PersonFaces:
    """The faces one person has across accounts, so an avatar can use any that still exists."""

    def faces(person_id: str) -> list[str]:
        from immich_memories.analysis.sources.person_resolution import store_people
        from immich_memories.db import open_store
        from immich_memories.people.companion import load_document

        for person in store_people(load_document(open_store(config))):
            ids = [person.person_id, *(alias.face_id for alias in person.aliases)]
            if person_id in ids:
                return list(dict.fromkeys([person_id, *ids]))
        return [person_id]

    return faces


def immich_face(config: Annotated[Config, Depends(current_config)]) -> PreviewFetcher:
    """Fetch a person's face crop from its owning account."""

    def fetch(person_id: str, account: str) -> bytes | None:
        from immich_memories.api.sync_client import SyncImmichClient
        from immich_memories.web.media_scope import connection_for

        connection = connection_for(config.immich, account)
        if not connection.url or not connection.api_key:
            return None
        try:
            with SyncImmichClient(base_url=connection.url, api_key=connection.api_key) as client:
                return client.get_person_thumbnail(person_id)
        except Exception:  # noqa: BLE001 - a missing face is an empty avatar, not a 500
            return None

    return fetch


# Who an Immich server says a key belongs to: (url, key, api version policy) -> display name.
Greeter = Callable[[str, str, str], str]


def immich_greeter() -> Greeter:
    """Ask a server who the key belongs to; raises ImmichAPIError when it will not say."""

    def greet(url: str, key: str, version: str) -> str:
        from immich_memories.api.sync_client import SyncImmichClient

        with SyncImmichClient(base_url=url, api_key=key, api_version=version) as client:
            user = client.get_current_user()
        return user.name or user.email

    return greet


def config_file() -> Path:
    from immich_memories.config import get_config_path

    return get_config_path()


def answers(config: Annotated[Config, Depends(current_config)]) -> AnswerCache:
    """Slow answers (suggestions, trips) served from their last run and refreshed behind the page."""
    return answer_cache(config)


def ui_locale(
    accept_language: Annotated[str, Header()] = "",
    x_ui_language: Annotated[str, Header()] = "",
) -> str | None:
    """The language of the page asking: the one the viewer chose (`X-UI-Language`) or the
    browser's. A caller that names neither (a script) gets None, and the film's language."""
    from immich_memories.i18n import resolve_ui_locale

    if not accept_language and not x_ui_language:
        return None
    return resolve_ui_locale(accept_language, preference=x_ui_language or "auto")


UiLocale = Annotated[str | None, Depends(ui_locale)]
