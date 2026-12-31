"""Turn the CSV from export_csv.py into one self-contained HTML report.

    uv run --project survey python survey/scripts/export_csv.py > responses.csv
    uv run --project survey python survey/scripts/report.py responses.csv -o report.html
    ... | uv run --project survey python survey/scripts/report.py --source app -o app-only.html

A day whose row count reached the service's daily cap (`--daily-cap`, default 2000) is flagged: a
patient bot spread over many networks can fill a day with junk, so such a day is likely
bot-filled. `--exclude-capped-days` leaves those days out of the report.

No network, no external assets, no JavaScript. Every value read from the CSV is untrusted text
written by strangers: it goes through `esc()` before it touches the page.
"""

from __future__ import annotations

import argparse
import csv
import html
import io
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.features import FEATURES  # noqa: E402
from app.setup_fields import LEGACY_ALIASES, LEGACY_LABELS, SETUP_FIELDS  # noqa: E402

TEXT_FIELDS = [
    ("liked_most", "What did you like most?"),
    ("missed_most", "What do you miss most?"),
    ("hurdles", "What got in your way?"),
    ("other", "Anything else?"),
]
SCHEDULER = [
    ("yes", "Uses the scheduler"),
    ("no", "Knows it, doesn't use it"),
    ("didnt_know", "Didn't know it existed"),
]
DEFAULT_DAILY_CAP = 2000  # the service's SURVEY_DAILY_CAP default
MIN_FOR_PERCENT = 20  # below this, one person moves a share by more than 5 points
UNKNOWN_VERSION = "unknown"
NOT_ASKED = "not asked"  # rows from before the setup questions existed


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


@dataclass(frozen=True)
class Row:
    day: str
    source: str
    version: str
    interface: str
    uses_other: bool
    scheduler: str
    features: tuple[str, ...]
    setup: dict[str, str]
    texts: dict[str, str]


FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")  # what export_csv.py neutralises


def unquote_export(value: str) -> str:
    """Undo export_csv.py's leading quote, only where it put one (a quote before a formula start)."""
    if value.startswith("'") and value[1:].startswith(FORMULA_STARTS):
        return value[1:]
    return value


def unquote_free_text(value: str) -> str:
    """Exactly one leading quote, which export_csv.py puts in front of every non-empty answer."""
    return value[1:] if value.startswith("'") else value


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"true", "t", "1", "yes"}


def parse_rows(handle: io.TextIOBase) -> list[Row]:
    rows = []

    def field(rec: dict, name: str) -> str:
        """One CSV cell as stored: stripped, and without the quote the export put in front."""
        return unquote_export((rec.get(name) or "").strip())

    for rec in csv.DictReader(handle):
        feats = tuple(f for f in field(rec, "features").split("|") if f)
        rows.append(
            Row(
                day=field(rec, "day"),
                source=field(rec, "source"),
                version=field(rec, "version") or UNKNOWN_VERSION,
                interface=field(rec, "interface"),
                uses_other=_truthy(rec.get("uses_other_interface") or ""),
                scheduler=field(rec, "uses_scheduler"),
                features=feats,
                setup={
                    k: LEGACY_ALIASES.get(k, {}).get(v, v)
                    for k in SETUP_FIELDS
                    for v in [field(rec, k) or NOT_ASKED]
                },
                texts={k: unquote_free_text((rec.get(k) or "").strip()) for k, _ in TEXT_FIELDS},
            )
        )
    return rows


def capped_days(rows: list[Row], daily_cap: int) -> dict[str, int]:
    """Days whose row count reached the cap, with that count."""
    counts = Counter(r.day for r in rows if r.day)
    return {day: n for day, n in sorted(counts.items()) if n >= daily_cap}


def pct(count: int, base: int) -> float:
    return 100.0 * count / base if base else 0.0


def fmt_pct(count: int, base: int) -> str:
    """The share, or "2 of 3" while the group is too small for a percentage to mean anything."""
    if base < MIN_FOR_PERCENT:
        return f"{count} of {base}"
    return f"{pct(count, base):.0f}% (n={base})"


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def version_key(version: str) -> tuple:
    if version == UNKNOWN_VERSION:
        return (1, ())
    parts = tuple(int(p) if p.isdigit() else 0 for p in re.findall(r"\d+", version))
    return (0, parts, version)


def bar(value: float) -> str:
    width = max(0.0, min(100.0, value))
    return f'<span class="bar"><span class="fill" style="width:{width:.1f}%"></span></span>'


# ---- sections ----

SECTIONS = [
    ("words", "In their words"),
    ("interface", "Interface"),
    ("scheduler", "Scheduler"),
    ("films", "Kinds of films"),
    ("setup", "Setup"),
    ("versions", "Versions"),
]


def heading(anchor: str) -> str:
    return f"<h2 id='{anchor}'>{dict(SECTIONS)[anchor]}</h2>"


def section_capped(capped: dict[str, int], daily_cap: int, excluded: bool) -> str:
    if not capped:
        return ""
    days = ", ".join(f"{esc(d)} ({n} rows)" for d, n in capped.items())
    action = (
        "These days are excluded from this report."
        if excluded
        else ("Consider discarding them (rerun with --exclude-capped-days).")
    )
    return (
        f"<p class='callout'>Days that hit the cap of {daily_cap} rows: {days}. "
        f"This day hit the cap: likely bot-filled, consider discarding. {action}</p>"
    )


def section_header(rows: list[Row], source: str) -> str:
    days = sorted(r.day for r in rows if r.day)
    by_source = Counter(r.source for r in rows)
    span = f"{esc(days[0])} to {esc(days[-1])}" if days else "n/a"
    scope = "" if source == "all" else f" Filtered to source: {esc(source)}."
    few = (
        f"<p class='callout'>{plural(len(rows), 'answer')} so far: too few to read a trend, so the "
        "tables show counts, not percentages.</p>"
        if len(rows) < MIN_FOR_PERCENT
        else ""
    )
    links = " ".join(f"<a href='#{anchor}'>{title}</a>" for anchor, title in SECTIONS)
    return (
        f"<p class='big'>{plural(len(rows), 'response')}</p>"
        f"<p>Days: {span}. App: {by_source.get('app', 0)}, README: {by_source.get('readme', 0)}."
        f"{scope}</p>"
        "<p class='note'>Every answer is self-reported and unverified: source, version, interface "
        "and setup included, whoever sends them. Self-selected respondents, no de-duplication "
        "possible, small numbers are noise.</p>"
        f"{few}<nav>{links}</nav>"
    )


def section_interface(rows: list[Row]) -> str:
    n = len(rows)
    gui = [r for r in rows if r.interface == "gui"]
    cli = [r for r in rows if r.interface == "cli"]
    items = []
    for label, group in (("GUI", gui), ("CLI", cli)):
        also = sum(1 for r in group if r.uses_other)
        items.append(
            f"<tr><td>{label}</td><td>{len(group)}</td><td>{fmt_pct(len(group), n)}</td>"
            f"<td>{bar(pct(len(group), n))}</td>"
            f"<td>{fmt_pct(also, len(group))}</td></tr>"
        )
    return (
        f"{heading('interface')}<table><tr><th>Main interface</th><th>Count</th><th>Share</th>"
        "<th></th><th>Also use the other one</th></tr>" + "".join(items) + "</table>"
    )


def section_scheduler(rows: list[Row]) -> str:
    n = len(rows)
    counts = Counter(r.scheduler for r in rows)
    out = []
    for slug, label in SCHEDULER:
        c = counts.get(slug, 0)
        out.append(
            f"<tr><td>{esc(label)}</td><td>{c}</td><td>{fmt_pct(c, n)}</td>"
            f"<td>{bar(pct(c, n))}</td></tr>"
        )
    for slug in sorted(set(counts) - {s for s, _ in SCHEDULER}):
        out.append(f"<tr><td>{esc(slug)}</td><td>{counts[slug]}</td><td></td><td></td></tr>")
    dk = counts.get("didnt_know", 0)
    call = (
        ""
        if n < MIN_FOR_PERCENT
        else f"<p class='callout'>{dk} of {n} didn't know the scheduler exists "
        f"({fmt_pct(dk, n)}). That is a discoverability signal.</p>"
    )
    return (
        f"{heading('scheduler')}<table><tr><th>Answer</th><th>Count</th><th>Share</th><th></th></tr>"
        + "".join(out)
        + "</table>"
        + call
    )


def section_features(rows: list[Row]) -> str:
    n = len(rows)
    gui = [r for r in rows if r.interface == "gui"]
    cli = [r for r in rows if r.interface == "cli"]
    counts: Counter[str] = Counter()
    for r in rows:
        counts.update(set(r.features))
    slugs = list(FEATURES) + sorted(set(counts) - set(FEATURES))
    slugs.sort(key=lambda s: (-counts.get(s, 0), s))
    ranked, split = [], []
    for s in slugs:
        label = esc(FEATURES.get(s, s))
        c = counts.get(s, 0)
        ranked.append(
            f"<tr><td>{label}</td><td>{c}</td><td>{fmt_pct(c, n)}</td>"
            f"<td>{bar(pct(c, n))}</td></tr>"
        )
        g = sum(1 for r in gui if s in r.features)
        k = sum(1 for r in cli if s in r.features)
        split.append(
            f"<tr><td>{label}</td><td>{fmt_pct(g, len(gui))}</td>"
            f"<td>{fmt_pct(k, len(cli))}</td></tr>"
        )
    return (
        f"{heading('films')}<p>Ticked by how many respondents, most first. "
        "Older rows used finer feature names; they are listed as they were stored.</p>"
        "<table><tr><th>Kind</th><th>Count</th><th>Share</th><th></th></tr>"
        + "".join(ranked)
        + "</table><h3>GUI vs CLI</h3><p>Share within each group.</p>"
        "<table><tr><th>Kind</th><th>GUI users</th><th>CLI users</th></tr>"
        + "".join(split)
        + "</table>"
    )


def section_setup(rows: list[Row]) -> str:
    """Rough setup buckets: counts and share per field, in the order the form lists them."""
    n = len(rows)
    parts = [
        f"{heading('setup')}<p>Rough buckets, as detected by the app or picked from the README.</p>"
    ]
    for field, (question, options) in SETUP_FIELDS.items():
        counts = Counter(r.setup[field] for r in rows)
        slugs = [*options, *sorted(set(counts) - set(options))]
        out = []
        for slug in slugs:
            if not counts.get(slug):
                continue
            label = options.get(slug) or LEGACY_LABELS.get(field, {}).get(slug, slug)
            out.append(
                f"<tr><td>{esc(label)}</td><td>{counts[slug]}</td><td>{fmt_pct(counts[slug], n)}</td>"
                f"<td>{bar(pct(counts[slug], n))}</td></tr>"
            )
        parts.append(
            f"<h3>{esc(question)}</h3><table><tr><th>Answer</th><th>Count</th><th>Share</th>"
            f"<th></th></tr>{''.join(out)}</table>"
        )
    return "".join(parts)


def section_versions(rows: list[Row]) -> str:
    n = len(rows)
    counts = Counter(r.version for r in rows)
    out = []
    for v in sorted(counts, key=version_key):
        label = "I don't know" if v == UNKNOWN_VERSION else v
        out.append(
            f"<tr><td>{esc(label)}</td><td>{counts[v]}</td><td>{fmt_pct(counts[v], n)}</td>"
            f"<td>{bar(pct(counts[v], n))}</td></tr>"
        )
    return (
        f"{heading('versions')}<table><tr><th>Version</th><th>Count</th><th>Share</th><th></th></tr>"
        + "".join(out)
        + "</table>"
    )


def section_text(rows: list[Row]) -> str:
    newest = sorted(rows, key=lambda r: r.day, reverse=True)
    parts = [f"{heading('words')}"]
    for key, title in TEXT_FIELDS:
        answers = [r for r in newest if r.texts[key]]
        parts.append(f"<h3>{esc(title)} <span class='count'>({len(answers)})</span></h3>")
        if not answers:
            parts.append("<p class='note'>Nothing yet.</p>")
            continue
        parts.append("<ul class='quotes'>")
        for r in answers:
            tag = f"{r.day} · {r.source} · {r.interface} · {r.version}"
            parts.append(f"<li><p>{esc(r.texts[key])}</p><small>{esc(tag)}</small></li>")
        parts.append("</ul>")
    return "".join(parts)


CSS = """
:root{color-scheme:light dark;--bg:#fff;--fg:#1b1b1f;--mute:#62666f;--line:#d9dbe0;
--accent:#2f6fdb;--card:#f5f6f8;--warn:#fff4d6}
@media (prefers-color-scheme:dark){:root{--bg:#16171a;--fg:#e8e9ec;--mute:#9a9ea8;
--line:#33363d;--accent:#6c9bff;--card:#1f2125;--warn:#3a3118}}
*{box-sizing:border-box}
body{font:16px/1.5 system-ui,-apple-system,"Segoe UI",Helvetica,Arial,sans-serif;
background:var(--bg);color:var(--fg);max-width:60rem;margin:0 auto;padding:2rem 1rem}
h1{margin:0 0 .5rem}h2{margin-top:2.5rem;border-bottom:1px solid var(--line);padding-bottom:.25rem}
h3{margin-top:1.5rem}.big{font-size:2rem;font-weight:700;margin:.25rem 0}
.note{color:var(--mute);font-size:.9rem}.count{color:var(--mute);font-weight:400;font-size:.9rem}
.callout{background:var(--warn);padding:.6rem .8rem;border-radius:6px}
table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:.35rem .5rem;border-bottom:1px solid var(--line);
vertical-align:middle}
th{font-size:.85rem;color:var(--mute)}
.bar{display:block;min-width:8rem;height:.8rem;background:var(--card);border-radius:4px;
overflow:hidden}
.fill{display:block;height:100%;background:var(--accent)}
.quotes{list-style:none;padding:0}
.quotes li{background:var(--card);border-radius:6px;padding:.5rem .8rem;margin:.5rem 0;
break-inside:avoid}
.quotes p{margin:0;white-space:pre-wrap;overflow-wrap:anywhere}
.quotes small{color:var(--mute)}
nav{display:flex;flex-wrap:wrap;gap:.4rem .9rem;margin:1rem 0}a{color:var(--accent)}
@media (max-width:40rem){body{padding:1rem .8rem}th,td{padding:.35rem .3rem;font-size:.9rem}
.bar{min-width:3.5rem}}
@media print{nav{display:none}body{max-width:none;padding:0}.bar,.fill{-webkit-print-color-adjust:exact;
print-color-adjust:exact}h2{break-after:avoid}tr{break-inside:avoid}}
"""


def render(
    rows: list[Row],
    source: str = "all",
    daily_cap: int = DEFAULT_DAILY_CAP,
    exclude_capped_days: bool = False,
) -> str:
    capped = capped_days(
        rows, daily_cap
    )  # the cap is across all sources, so count before filtering
    if exclude_capped_days:
        rows = [r for r in rows if r.day not in capped]
    if source != "all":
        rows = [r for r in rows if r.source == source]
    if not rows:
        body = section_capped(capped, daily_cap, exclude_capped_days)
        body += "<p class='big'>No responses yet.</p>"
        if source != "all":
            body += f"<p>Nothing for source: {esc(source)}.</p>"
    else:
        body = "".join(
            [
                section_capped(capped, daily_cap, exclude_capped_days),
                section_header(rows, source),
                section_text(rows),
                section_interface(rows),
                section_scheduler(rows),
                section_features(rows),
                section_setup(rows),
                section_versions(rows),
            ]
        )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Immich Memories survey report</title>"
        f"<style>{CSS}</style></head><body><h1>Immich Memories survey</h1>{body}</body></html>"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the survey HTML report from the export CSV.")
    ap.add_argument("csv_path", nargs="?", help="CSV from export_csv.py (default: stdin)")
    ap.add_argument("-o", "--output", default="survey-report.html")
    ap.add_argument("--source", choices=["app", "readme", "all"], default="all")
    ap.add_argument(
        "--daily-cap",
        type=int,
        default=DEFAULT_DAILY_CAP,
        help="the service's SURVEY_DAILY_CAP: a day with this many rows is flagged (default 2000)",
    )
    ap.add_argument(
        "--exclude-capped-days",
        action="store_true",
        help="leave the flagged days out of the report",
    )
    args = ap.parse_args(argv)
    if args.csv_path:
        with open(args.csv_path, newline="", encoding="utf-8") as fh:
            rows = parse_rows(fh)
    else:
        rows = parse_rows(io.StringIO(sys.stdin.read(), newline=""))
    Path(args.output).write_text(
        render(rows, args.source, args.daily_cap, args.exclude_capped_days), encoding="utf-8"
    )
    sys.stderr.write(f"wrote {args.output}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
