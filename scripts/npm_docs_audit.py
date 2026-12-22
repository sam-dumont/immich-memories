#!/usr/bin/env python3
"""Fail closed on high npm advisories; pass a dated, owner-approved review only on opt-in."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

# Owner-approved reviews: (package, locked version, advisory URL) -> the day the review expires.
# A review lists each locked version it covers; another version fails. Remove a review as soon as
# its fix ships, and on its expiry date at the latest; never extend one.
#
# Approved on 2026-12-22 for the documentation build only: domutils and css-what. Their fixes are
# ESM-only majors that cheerio 1.2.0 and cheerio-select 2.1.0, the newest, break on. Both run only
# while the docs build, on our own files: cheerio (blog plugin), css-select in svgo (svgr, cssnano)
# and pretty-error (html-webpack-plugin). Remove it once a cheerio/css-select chain takes the fixes.
DOCS_BUILD_EXPIRES = date(2027, 1, 22)
_ADVISORY = "https://github.com/advisories/"
REVIEWED: dict[tuple[str, str, str], date] = {
    (package, version, _ADVISORY + advisory): DOCS_BUILD_EXPIRES
    for package, versions, advisories in (
        (
            "domutils",
            ("2.8.0", "3.2.2"),
            (
                "GHSA-42h4-gpjh-8xhf",
                "GHSA-67qx-9g9r-35qr",
                "GHSA-qx47-vpjg-465w",
                "GHSA-f3vc-4w2g-4762",
                "GHSA-5pwf-qwq7-cwxj",
                "GHSA-pvqx-4ghw-x6gp",
            ),
        ),
        (
            "css-what",
            ("6.2.2",),
            ("GHSA-4x64-245j-54h4", "GHSA-2xp8-p559-r942", "GHSA-9j36-46c5-8qff"),
        ),
    )
    for version in versions
    for advisory in advisories
}
SEVERITIES = {"info", "low", "moderate", "high", "critical"}


def _versions(node: dict, packages: dict) -> set[str]:
    paths = node["nodes"]
    if not isinstance(paths, list) or not paths:
        raise ValueError("missing audited package paths")
    if not all(
        isinstance(path, str) and path.endswith("node_modules/" + node["name"]) for path in paths
    ):
        raise ValueError("wrong audited package path")
    versions = {packages[path]["version"] for path in paths}
    if not all(isinstance(version, str) for version in versions):
        raise ValueError("invalid locked version")
    return versions


def _release(version: object) -> tuple[int, ...]:
    if not isinstance(version, str):
        raise ValueError("invalid version")
    parts = version.split("-")[0].split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError("invalid version")
    return tuple(int(part) for part in parts)


def _downgrade(fix: dict, packages: dict) -> bool:
    """npm's only offer for an advisory with no patched release can be an older major of a direct
    dependency: that drops the dependent, it patches nothing. Any other concrete offer is a fix."""
    locked = packages["node_modules/" + fix["name"]]["version"]
    return _release(fix["version"]) < _release(locked)


def _open_review(key: tuple[str, str, str], today: date) -> bool:
    expires = REVIEWED.get(key)
    return expires is not None and today < expires


def _allowed(
    name: str, findings: dict, packages: dict, visiting: set[str], leaves: set[str], today: date
) -> bool:
    if name in visiting:
        return True
    node = findings[name]
    if node["name"] != name or node["severity"] not in SEVERITIES:
        raise ValueError("invalid advisory identity or severity")
    versions = _versions(node, packages)
    fix = node["fixAvailable"]
    if isinstance(fix, dict) and not _downgrade(fix, packages):
        return False
    via = node["via"]
    if not isinstance(via, list) or not via:
        raise ValueError("missing advisory evidence")
    if node["severity"] == "critical":
        return False
    allowed = True
    for source in via:
        if isinstance(source, str):
            allowed = (
                _allowed(source, findings, packages, visiting | {name}, leaves, today) and allowed
            )
        elif isinstance(source, dict):
            leaves.add(name)
            if fix is True:
                return False
            if source["severity"] == "critical":
                return False
            if source["name"] != name or source["severity"] not in SEVERITIES:
                raise ValueError("invalid advisory source")
            allowed = (
                all(_open_review((name, version, source["url"]), today) for version in versions)
                and allowed
            )
        else:
            raise ValueError("invalid advisory source")
    return allowed


def _accepted(name: str, findings: dict, packages: dict, today: date) -> bool:
    leaves: set[str] = set()
    accepted = _allowed(name, findings, packages, set(), leaves, today)
    if accepted and not leaves:
        raise ValueError("advisory graph has no leaf evidence")
    return accepted


def _validate_source(source: object, name: str, findings: dict) -> None:
    if isinstance(source, str):
        if source not in findings:
            raise ValueError("unknown advisory dependency")
    elif isinstance(source, dict):
        if source["name"] != name or source["severity"] not in SEVERITIES:
            raise ValueError("invalid advisory source")
        if not isinstance(source["url"], str):
            raise ValueError("invalid advisory URL")
    else:
        raise ValueError("invalid advisory source")


def evaluate(report: dict, lock: dict, *, reviewed: bool, today: date) -> int:
    """Return 0 for accepted findings, 1 for vulnerabilities, 2 for inconclusive input."""
    try:
        if report["auditReportVersion"] != 2 or "error" in report:
            raise ValueError("unsupported or failed npm audit")
        findings = report["vulnerabilities"]
        packages = lock["packages"]
        if not isinstance(findings, dict) or not isinstance(packages, dict):
            raise ValueError("invalid report or lock")
        for name, item in findings.items():
            if item["name"] != name or item["severity"] not in SEVERITIES:
                raise ValueError("invalid advisory identity or severity")
            _versions(item, packages)
            if not isinstance(item["via"], list) or not item["via"]:
                raise ValueError("missing advisory evidence")
            for source in item["via"]:
                _validate_source(source, name, findings)
            if not isinstance(item["fixAvailable"], (bool, dict)):
                raise ValueError("missing remediation evidence")
        counts = dict.fromkeys(SEVERITIES, 0)
        for item in findings.values():
            counts[item["severity"]] += 1
        counts["total"] = len(findings)
        if report["metadata"]["vulnerabilities"] != counts:
            raise ValueError("inconsistent audit counts")
        high = [
            name
            for name, item in findings.items()
            if item["severity"] in {"high", "critical"}
            or any(
                isinstance(source, dict) and source["severity"] in {"high", "critical"}
                for source in item["via"]
            )
        ]
        if not high:
            return 0
        if not reviewed:
            return 1
        return 0 if all(_accepted(name, findings, packages, today) for name in high) else 1
    except (KeyError, TypeError, ValueError):
        return 2


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--audit-exit", type=int, required=True)
    parser.add_argument("--reviewed", action="store_true")
    args = parser.parse_args()
    try:
        report = json.load(sys.stdin)
        lock = json.loads(args.lock.read_text())
        result = evaluate(report, lock, reviewed=args.reviewed, today=date.today())
        counts = report["metadata"]["vulnerabilities"]
        expected_exit = int(bool(counts["high"] + counts["critical"]))
        if args.audit_exit != expected_exit:
            result = 2
    except (OSError, KeyError, TypeError, ValueError):
        result = 2
    print(
        f"npm audit of {args.lock}: "
        + {
            0: "accepted at the existing high threshold.",
            1: "unreviewed, fixable, changed or expired high advisory: refused.",
            2: "inconclusive: refused.",
        }[result]
    )
    if result == 0 and args.reviewed and REVIEWED:
        print(f"The next advisory review expires {min(REVIEWED.values())}.")
    sys.exit(result)


if __name__ == "__main__":
    main()
