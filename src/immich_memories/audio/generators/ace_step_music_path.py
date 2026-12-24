"""Whether a film's music comes from ACE Music V1 Flash, ACE-Step XL or the bundled library.

Flash beat ACE-Step XL in a blind round and is the music model: on a host that holds it and has
it installed, `auto` generates with Flash. Generated music is clearly better on the 4B XL turbo
model than on the 2B one, so a host without Flash generates only when the music will come from
XL. Everything else plays a bundled track.

| mode | configured variant   | what decides                  | path                   |
|------|----------------------|-------------------------------|------------------------|
| lib  | auto                 | host memory, Flash installed  | Flash, else XL, else bundled |
| lib  | flash                | host memory, Flash installed  | Flash, else bundled    |
| lib  | an XL variant        | nothing: used as written      | XL                     |
| lib  | turbo / base / other | nothing: used as written      | 2B, with a warning     |
| api  | auto / flash, with flash_api_url | nothing: the Flash service decides | Flash service, else bundled |
| api  | xl-turbo (asserted)  | the owner says the server runs XL | server's model     |
| api  | anything else        | the server's /health          | XL, else bundled       |

A server that does not say which model it runs (an old build, or nothing loaded yet) is
treated as not XL: a film then plays a track known to be good rather than one that may not
be. Setting ``model_variant: xl-turbo`` in API mode states that the server runs XL and
skips the question.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import httpx

from immich_memories.audio.generators import flash_environment
from immich_memories.audio.generators.ace_step_model_choice import (
    FLASH_VARIANT,
    XL_VARIANT,
    HostMemory,
    flash_fits,
    flash_rungs,
    is_auto,
    is_flash,
    is_xl,
    measure_host,
    xl_fits,
)
from immich_memories.audio.generators.flash_plan import FlashPlan
from immich_memories.operational_warnings import coded

logger = logging.getLogger(__name__)

# The engine of a film whose Flash takes are made by a Flash service on another host.
FLASH_API_ENGINE = "flash_api"

_PROBE_TIMEOUT_SECONDS = 5.0
_PROBE_ATTEMPTS = 3
_PROBE_RETRY_SECONDS = 2.0
_WARNED: set[str] = set()


@dataclass(frozen=True, slots=True)
class MusicPath:
    """Which source a film's music takes, and why when it is not generated.

    ``reason`` is a coded warning (`operational_warnings`): a film's run keeps it and words
    it in the film's language; a check reads it with `render_warning`.
    """

    generate: bool
    reason: str = ""
    notice: str | None = None
    # The model that makes the music when it is generated: "flash" or "ace_step".
    engine: str = "ace_step"
    # Flash's rungs on this host, best first, and whether ACE-Step XL stands behind them.
    # A take that fails on one rung falls to the next, then to the bundled library.
    rungs: tuple[FlashPlan, ...] = ()
    xl_after: bool = False


def decide_music_path(
    *,
    mode: str,
    configured: str,
    host: HostMemory,
    server_model: str | None,
    flash_installed: bool = False,
    xl_installed: bool = False,
) -> MusicPath:
    """The decision table: ``mode`` is the mode that will run (``lib`` or ``api``)."""
    if mode == "api":
        return _api_path(configured, server_model)
    if is_flash(configured) or (is_auto(configured) and flash_fits(host) and flash_installed):
        return _flash_path(host, flash_installed, xl_installed)
    if is_auto(configured):
        if xl_fits(host):
            return MusicPath(True)
        if flash_fits(host):
            return MusicPath(False, coded("music_flash_missing"))
        return MusicPath(False, _host_reason(host))
    if is_xl(configured):
        return MusicPath(True)
    return MusicPath(
        True,
        notice=(
            f"ACE-Step model_variant '{configured}' loads a 2B model, which makes weaker music "
            "than XL. Set model_variant to 'auto' or 'xl-turbo' to use XL, or let films use the "
            "bundled library on a host without room for it."
        ),
    )


def _flash_path(host: HostMemory, flash_installed: bool, xl_installed: bool = False) -> MusicPath:
    if not flash_fits(host):
        return MusicPath(False, _host_reason(host))
    if not flash_installed:
        return MusicPath(False, coded("music_flash_missing"))
    return MusicPath(
        True,
        engine="flash",
        rungs=flash_rungs(host),
        xl_after=xl_installed and xl_fits(host),
    )


def _api_path(configured: str, server_model: str | None) -> MusicPath:
    if is_xl(configured):
        return MusicPath(True)
    if server_model is None:
        return MusicPath(False, coded("music_server_unknown"))
    if is_xl(server_model):
        return MusicPath(True)
    return MusicPath(False, coded("music_server_not_xl", model=server_model))


def _host_reason(host: HostMemory) -> str:
    if host.unified_gib is not None:
        return coded("music_host_unified", gib=f"{host.unified_gib:.0f}")
    if host.gpu_gib is not None:
        return coded("music_host_gpu", gib=f"{host.gpu_gib:.0f}")
    return coded("music_host_none")


def local_check_profile(configured: str, host: HostMemory) -> tuple[MusicPath, str]:
    """What a local music check generates with: a lib-mode film's decision on this host.

    Returns that decision and the variant it loads: Flash when films take it here, XL for
    ``auto`` otherwise, else the configured one. A check that passes on any other model
    proves nothing about the films.
    """
    path = decide_music_path(
        mode="lib",
        configured=configured,
        host=host,
        server_model=None,
        flash_installed=flash_environment.is_ready(),
    )
    if path.engine == "flash":
        return path, FLASH_VARIANT
    return path, XL_VARIANT if is_auto(configured) else configured


def server_model(api_url: str) -> str | None:
    """The DiT model the ACE-Step API server reports on ``/health``; None when it cannot say."""
    for attempt in range(_PROBE_ATTEMPTS):
        try:
            response = httpx.get(f"{api_url.rstrip('/')}/health", timeout=_PROBE_TIMEOUT_SECONDS)
            response.raise_for_status()
            loaded = response.json().get("data", {}).get("loaded_model")
        except (httpx.HTTPError, ValueError, AttributeError, OSError) as exc:
            # A server busy decoding audio drops one probe; only a repeat means it cannot say.
            transient = isinstance(exc, httpx.TransportError) or (
                isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500
            )
            if transient and attempt + 1 < _PROBE_ATTEMPTS:
                time.sleep(_PROBE_RETRY_SECONDS)
                continue
            return None
        return loaded if isinstance(loaded, str) and loaded else None
    return None


def _flash_service_wanted(settings) -> bool:
    """Whether films take Flash from a Flash service: API mode, a service URL, Flash or auto."""
    return bool(
        settings.mode == "api"
        and settings.flash_api_url
        and (is_flash(settings.model_variant) or is_auto(settings.model_variant))
    )


def flash_composes(settings) -> bool:
    """Whether generated music is Flash's here, without measuring a host or asking a server."""
    if not settings.enabled:
        return False
    if _flash_service_wanted(settings):
        return True
    variant = settings.model_variant
    return settings.mode == "lib" and (
        is_flash(variant) or (is_auto(variant) and flash_environment.is_ready())
    )


def music_path_for(settings) -> MusicPath:
    """The path for a configured ACE-Step: measures this host, or asks the server."""
    from immich_memories.audio.generators.ace_step_isolated import isolated_python
    from immich_memories.audio.generators.ace_step_runtime import is_ace_step_importable

    flash = settings.mode == "lib" and flash_environment.is_ready()
    wants_flash = settings.mode == "lib" and (
        is_flash(settings.model_variant) or (is_auto(settings.model_variant) and flash)
    )
    runs_here = settings.mode == "lib" and (isolated_python() or is_ace_step_importable())
    if _flash_service_wanted(settings):
        # Not probed here: a service that does not answer fails the take, and the film plays
        # the bundled library (`FlashApiBackend.is_available`).
        path = MusicPath(True, engine=FLASH_API_ENGINE)
    elif wants_flash:
        path = decide_music_path(
            mode="lib",
            configured=settings.model_variant,
            host=measure_host(),
            server_model=None,
            flash_installed=flash,
            xl_installed=bool(runs_here),
        )
    elif runs_here:
        path = decide_music_path(
            mode="lib",
            configured=settings.model_variant,
            host=measure_host(),
            server_model=None,
        )
    elif is_xl(settings.model_variant):
        path = decide_music_path(
            mode="api", configured=settings.model_variant, host=HostMemory(), server_model=None
        )
    else:
        path = decide_music_path(
            mode="api",
            configured=settings.model_variant,
            host=HostMemory(),
            server_model=server_model(settings.api_url),
        )
    if path.notice and path.notice not in _WARNED:
        _WARNED.add(path.notice)
        logger.warning(path.notice)
    return path


__all__ = [
    "FLASH_API_ENGINE",
    "XL_VARIANT",
    "MusicPath",
    "decide_music_path",
    "local_check_profile",
    "music_path_for",
    "server_model",
]


def ladder_text(path: MusicPath) -> str:
    """The rungs a film's music tries on this host, best first, ending at the bundled library."""
    names = [f"Flash {rung.name}" for rung in path.rungs]
    if path.engine == FLASH_API_ENGINE:
        names = ["Flash server"]
    if path.xl_after:
        names.append("ACE-Step XL")
    return " -> ".join([*names, "bundled library"])
