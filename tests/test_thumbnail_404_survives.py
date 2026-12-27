"""A missing asset must cost one photo, not the whole run.

Found by the capability matrix: after 409 seconds of analysis a single
`GET /assets/<id>/thumbnail` returning 404 ended the generation. In a library
of tens of thousands of assets something is always mid-import or just deleted,
so this is routine rather than exceptional.

The photo call site already meant to be tolerant, but it caught
`(OSError, RuntimeError, ValueError)`, and Immich raises `ImmichNotFoundError`,
which inherits from `ImmichAPIError` and none of those.
"""

from __future__ import annotations

import ast
import inspect
from collections.abc import Collection
from pathlib import Path

import pytest

from immich_memories.api.immich import ImmichNotFoundError
from immich_memories.photos import photo_pipeline

# Every place these modules reach Immich. Enumerated rather than pattern-matched,
# because one of them had no guard at all.
_NETWORK_CALLS = ("thumbnail_fn", "download_fn")


def _raise_404(*args: object, **kwargs: object) -> bytes:
    raise ImmichNotFoundError("Resource not found", status_code=404)


def test_rendering_skips_a_photo_whose_original_is_gone(tmp_path: Path) -> None:
    """`render_single_photo` returns None for a skip; callers do `if clip:`."""
    asset = pytest.importorskip("immich_memories.api.models").Asset(
        id="gone",
        type="IMAGE",
        fileCreatedAt="2026-01-05T00:00:00Z",
        fileModifiedAt="2026-01-05T00:00:00Z",
        updatedAt="2026-01-05T00:00:00Z",
        width=4032,
        height=3024,
    )
    config = photo_pipeline.PhotoConfig()

    result = photo_pipeline.render_single_photo(
        asset, config, 1920, 1080, tmp_path, download_fn=_raise_404
    )

    assert result is None


def _guards(tree: ast.Module, call: ast.Call) -> list[str]:
    """What stands around a call, innermost first: a handler naming ImmichAPIError as "guard", and
    the function it is written in, whose own calls then need one."""
    around: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and call in ast.walk(node):
            around.append(node.name)
        if isinstance(node, ast.Try) and any(call in ast.walk(line) for line in node.body):
            named = [ast.unparse(handler.type) for handler in node.handlers if handler.type]
            if any("ImmichAPIError" in name for name in named):
                return ["guard"]
    return around


def _unguarded(tree: ast.Module, names: Collection[str], seen: frozenset[str]) -> list[str]:
    """The calls of ``names`` a 404 would leave through: neither they nor every call of the
    function they are in stand in a try that names ImmichAPIError."""
    left = []
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in names
    ]
    assert calls, f"nothing here calls {sorted(names)}"
    for call in calls:
        around = _guards(tree, call)
        if around == ["guard"]:
            continue
        callers = set(around) - seen
        if (
            not callers
            or not _is_called(tree, callers)
            or _unguarded(tree, callers, seen | callers)
        ):
            left.append(f"line {call.lineno}: {ast.unparse(call)}")
    return left


def _is_called(tree: ast.Module, names: Collection[str]) -> bool:
    return any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in names
        for node in ast.walk(tree)
    )


def test_every_immich_call_is_guarded_against_a_missing_asset() -> None:
    """Each network call must sit under a guard naming ImmichAPIError, its own or its caller's.

    Read from the syntax, so it holds however far the guard is from the call. Guards around JPEG
    decoding should stay narrow, and swallowing an API error there would hide a real fault rather
    than tolerate an expected one.
    """
    tree = ast.parse(inspect.getsource(photo_pipeline))

    assert _unguarded(tree, _NETWORK_CALLS, frozenset()) == []


@pytest.mark.parametrize(
    ("guard", "found"),
    [
        ("(OSError, ImmichAPIError)", []),
        ("(OSError, ValueError)", ["line 2: download_fn(asset)"]),
    ],
)
def test_a_guard_in_the_caller_counts_only_when_it_names_the_error(guard, found) -> None:
    source = (
        "def fetch(asset):\n    download_fn(asset)\n\n"
        f"def render(asset):\n    try:\n        fetch(asset)\n    except {guard}:\n        pass\n"
    )

    assert _unguarded(ast.parse(source), _NETWORK_CALLS, frozenset()) == found
