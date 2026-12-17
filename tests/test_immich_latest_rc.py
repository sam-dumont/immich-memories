"""The rc gate leg tests Immich's newest release candidate, and only one that is ahead."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "immich_latest_rc.py"
DIGEST = "sha256:" + "82fbc2693b38ea1e" * 4


@pytest.fixture(scope="module")
def latest_rc():
    spec = importlib.util.spec_from_file_location("immich_latest_rc", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _release(tag: str, *, draft: bool = False) -> dict[str, object]:
    return {"tag_name": tag, "prerelease": "-rc." in tag, "draft": draft}


def test_a_candidate_ahead_of_a_later_published_patch_release_is_tested(latest_rc):
    # Immich's real order on 2026-12-16: 4.0.0-rc.3 first, then 3.4.3 the same day.
    releases = [_release(t) for t in ("v4.0.0-rc.3", "v3.4.3", "v4.0.0-rc.2", "v3.4.2")]

    assert latest_rc.latest_candidate(releases) == "v4.0.0-rc.3"


def test_once_the_final_ships_its_candidates_are_not_tested(latest_rc):
    releases = [_release(t) for t in ("v4.0.0", "v4.0.0-rc.3", "v3.4.3")]

    assert latest_rc.latest_candidate(releases) is None


def test_candidates_compare_by_number_and_drafts_and_odd_tags_are_skipped(latest_rc):
    releases = [
        _release("v4.1.0-rc.10"),
        _release("v4.1.0-rc.9"),
        _release("v4.2.0-rc.1", draft=True),
        {"tag_name": "v4.3.0-beta", "prerelease": True, "draft": False},
        {"tag_name": "v4.4.0-rc.1", "prerelease": False, "draft": False},
        _release("v4.0.2"),
    ]

    assert latest_rc.latest_candidate(releases) == "v4.1.0-rc.10"


def _serve(monkeypatch, latest_rc, releases: list[dict[str, object]]) -> list[str]:
    asked: list[str] = []

    def answer(url, headers, method="GET"):
        asked.append(url)
        if url == latest_rc.RELEASES_URL:
            return json.dumps(releases).encode(), {}
        if "/token" in url:
            return json.dumps({"token": "anonymous"}).encode(), {}
        assert method == "HEAD"
        return b"", {"Docker-Content-Digest": DIGEST}

    # WHY: GitHub's releases API and GHCR are the network boundary.
    monkeypatch.setattr(latest_rc, "_request", answer)
    return asked


def test_prints_the_candidate_pinned_by_its_digest(monkeypatch, capsys, latest_rc):
    asked = _serve(monkeypatch, latest_rc, [_release("v4.0.0-rc.3"), _release("v3.4.3")])

    assert latest_rc.main() == 0

    out = capsys.readouterr().out
    assert out == f"ghcr.io/immich-app/immich-server:v4.0.0-rc.3@{DIGEST}\n"
    assert asked[-1].endswith("/manifests/v4.0.0-rc.3")


def test_no_candidate_ahead_prints_nothing_and_succeeds(monkeypatch, capsys, latest_rc):
    _serve(monkeypatch, latest_rc, [_release("v4.0.0"), _release("v4.0.0-rc.3")])

    assert latest_rc.main() == 0
    assert capsys.readouterr().out == ""


def test_an_unreachable_github_fails_rather_than_skipping(monkeypatch, capsys, latest_rc):
    def unreachable(url, headers, method="GET"):
        raise OSError("connection refused")

    # WHY: the network boundary, failing.
    monkeypatch.setattr(latest_rc, "_request", unreachable)

    assert latest_rc.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "connection refused" in captured.err
