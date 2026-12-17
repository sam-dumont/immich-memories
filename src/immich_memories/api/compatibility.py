"""Immich API-version compatibility policy and resolution."""

from __future__ import annotations

from enum import StrEnum
from typing import assert_never


class ApiVersionPolicy(StrEnum):
    """Configured strategy for selecting the Immich API version."""

    AUTO = "auto"
    V2 = "v2"
    V3 = "v3"
    V4 = "v4"


class ResolvedApiVersion(StrEnum):
    """Immich API version selected for requests.

    Immich 4 takes the requests Immich 3 takes (no device ids on upload, durations in
    milliseconds), so a 4.x server resolves to ``V3``: the value names the wire format,
    not the server's major.
    """

    V2 = "v2"
    V3 = "v3"


class UnsupportedImmichVersion(RuntimeError):
    """Raised when automatic detection finds an unsupported server version."""


def resolve_api_version(policy: ApiVersionPolicy, server_major: int | None) -> ResolvedApiVersion:
    """Resolve a configured policy against an optional detected server major."""
    if policy is ApiVersionPolicy.V2:
        return ResolvedApiVersion.V2
    if policy is ApiVersionPolicy.V3 or policy is ApiVersionPolicy.V4:
        return ResolvedApiVersion.V3
    if policy is ApiVersionPolicy.AUTO:
        if server_major == 2:
            return ResolvedApiVersion.V2
        if server_major in (3, 4):
            return ResolvedApiVersion.V3
        raise UnsupportedImmichVersion(
            f"Unsupported Immich major version {server_major}. "
            "Supported major versions are 2, 3 and 4. "
            "Set immich.api_version to 'v2', 'v3' or 'v4' to use an explicit override."
        )
    assert_never(policy)
