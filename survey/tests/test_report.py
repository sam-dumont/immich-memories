from __future__ import annotations

import csv
import importlib.util
import io
import re
import sys
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "survey_report", Path(__file__).resolve().parent.parent / "scripts" / "report.py"
)
report = importlib.util.module_from_spec(_spec)
sys.modules["survey_report"] = report
_spec.loader.exec_module(report)

COLUMNS = [
    "id", "day", "source", "version", "interface", "uses_other_interface",
    "uses_scheduler", "features", "liked_most", "missed_most", "hurdles", "other",
    "install_tier", "music_generation", "cpu_cores", "gpu", "ram", "runs_on",
]  # fmt: skip


def make_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS)
    w.writeheader()
    for i, r in enumerate(rows):
        base = {
            "id": str(i), "day": "2026-01-01", "source": "app", "version": "1.0.0",
            "interface": "gui", "uses_other_interface": "False", "uses_scheduler": "no",
            "features": "", "liked_most": "", "missed_most": "", "hurdles": "", "other": "",
            "install_tier": "", "music_generation": "", "cpu_cores": "", "gpu": "",
            "ram": "", "runs_on": "",
        }  # fmt: skip
        w.writerow({**base, **r})
    return buf.getvalue()


def build(rows: list[dict], source: str = "all") -> str:
    parsed = report.parse_rows(io.StringIO(make_csv(rows)))
    return report.render(parsed, source)


SAMPLE = [
    {"interface": "gui", "features": "period|people", "uses_scheduler": "yes",
     "uses_other_interface": "True", "day": "2026-01-02"},
    {"interface": "gui", "features": "period", "uses_scheduler": "didnt_know"},
    {"interface": "cli", "features": "period|trips", "source": "readme",
     "version": "", "day": "2026-01-05"},
    {"interface": "cli", "features": "", "version": "1.10.0", "uses_scheduler": "didnt_know"},
]  # fmt: skip


def test_counts_and_percentages():
    page = build(SAMPLE * 10)
    assert "40 responses" in page
    assert "2026-01-01 to 2026-01-05" in page
    assert "App: 30, README: 10" in page
    # GUI 20 of 40, CLI 20 of 40
    assert "50% (n=40)" in page
    # one of two GUI users also uses CLI
    assert "<td>50% (n=20)</td></tr>" in page
    assert "20 of 40 didn't know" in page and "discoverability" in page


def test_a_handful_of_answers_shows_counts_and_no_percentage():
    page = build(SAMPLE[:3])
    body = page.split("</style>")[1]
    assert "3 responses" in body
    assert not re.search(r"\d%\s*\(n=", body)
    assert "2 of 3" in body
    assert "counts, not percentages" in body
    assert "discoverability" not in body


def test_a_small_group_inside_a_big_report_gets_counts_too():
    page = build([{"interface": "gui", "features": "period"}] * 25
                 + [{"interface": "cli", "features": "period"}] * 2)  # fmt: skip
    assert "<td>100% (n=25)</td><td>2 of 2</td>" in page
    assert "counts, not percentages" not in page


def test_one_answer_is_a_response_not_responses():
    assert "1 response<" in build(SAMPLE[:1])


def test_the_words_come_before_the_charts_and_the_top_links_to_each_part():
    page = build(SAMPLE)
    assert page.index("In their words") < page.index("Main interface")
    for anchor in re.findall(r"href='#([a-z]+)'", page):
        assert f"id='{anchor}'" in page
    assert len(re.findall(r"href='#", page)) == 6


def test_feature_ranking_and_split():
    page = build(SAMPLE * 10)
    assert page.index("Period films") < page.index("People films")
    assert "Trip films" in page
    # period: 2 of 2 GUI users, 1 of 2 CLI users
    assert "<td>100% (n=20)</td><td>50% (n=20)</td>" in page


def test_unknown_feature_slug_listed_escaped():
    page = build([{"features": "weird<b>|period|titles"}])
    assert "weird&lt;b&gt;" in page
    assert "weird<b>" not in page
    assert "titles" in page  # an old slug is listed as it was stored


def test_versions_sorted_with_null():
    page = build(SAMPLE)
    order = [page.index(v) for v in ("<td>1.0.0</td>", "<td>1.10.0</td>", "<td>I don&#x27;t know")]
    assert order == sorted(order)


def test_empty_csv_does_not_crash():
    page = report.render(report.parse_rows(io.StringIO(make_csv([]))))
    assert "No responses yet" in page
    page = report.render(report.parse_rows(io.StringIO("")))
    assert "No responses yet" in page


def test_source_filter():
    page = build(SAMPLE, "readme")
    assert "1 response<" in page
    assert "Filtered to source: readme" in page
    assert "No responses yet" in build(SAMPLE[:1], "readme")


def test_free_text_newest_first_with_counts():
    page = build([
        {"liked_most": "older one", "day": "2026-01-01"},
        {"liked_most": "newer one", "day": "2026-02-01", "source": "readme"},
    ])  # fmt: skip
    assert "(2)" in page
    assert "(0)" in page
    assert page.index("newer one") < page.index("older one")
    assert "2026-02-01 · readme · gui · 1.0.0" in page


EVIL = [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    '"><svg onload=alert(1)>',
    "javascript:alert(1)",
]


def test_untrusted_text_is_inert():
    rows = [{"liked_most": e, "missed_most": e, "hurdles": e, "other": e, "version": e}
            for e in EVIL]  # fmt: skip
    rows.append({"features": "<script>x</script>", "source": '"><x'})
    page = build(rows)
    assert "<script" not in page
    assert "<img" not in page
    assert "<svg" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "&lt;img src=x onerror=alert(1)&gt;" in page
    assert "&quot;&gt;&lt;svg" in page
    # no raw attribute-breaking quote followed by a tag opener anywhere
    assert '"><svg' not in page
    assert '"><x' not in page


def test_no_external_references():
    page = build(SAMPLE)
    assert not re.search(r"<link[^>]+href", page)
    assert "<script" not in page
    assert not re.search(r"<(img|iframe|source)[^>]+src", page)
    assert "http://" not in page
    assert "https://" not in page
    assert "@import" not in page
    assert "url(" not in page


def test_main_writes_file_from_path(tmp_path: Path):
    src = tmp_path / "in.csv"
    src.write_text(make_csv(SAMPLE))
    out = tmp_path / "out.html"
    assert report.main([str(src), "-o", str(out), "--source", "app"]) == 0
    assert "3 responses" in out.read_text()


def test_main_rejects_bad_source(tmp_path: Path):
    with pytest.raises(SystemExit):
        report.main(["--source", "other", "-o", str(tmp_path / "x.html")])


def test_setup_section_counts_each_field_with_n():
    page = build([
        {"install_tier": "gpu", "ram": "17_32", "gpu": "nvidia", "runs_on": "docker"},
        {"install_tier": "gpu", "ram": "le8", "gpu": "apple", "runs_on": "macos"},
        {"install_tier": "full", "ram": "unknown", "gpu": "nvidia", "runs_on": "docker"},
        {},  # a row from before the setup questions
    ] * 10)  # fmt: skip
    assert "<h2 id='setup'>Setup</h2>" in page
    assert "gpu (light models)</td><td>20</td><td>50% (n=40)</td>" in page
    assert "In Docker or a container</td><td>20</td><td>50% (n=40)</td>" in page
    assert "not asked</td><td>10</td><td>25% (n=40)</td>" in page
    assert "NVIDIA (NVENC, CUDA)</td><td>20</td><td>50% (n=40)</td>" in page
    assert "Apple Silicon (VideoToolbox, Metal)</td><td>10</td><td>25% (n=40)</td>" in page


def test_rows_from_the_old_yes_no_question_still_load_and_are_labelled():
    page = build([
        {"gpu": "yes"}, {"gpu": "yes"}, {"gpu": "no"}, {"gpu": "none"}, {"gpu": "amd"},
    ] * 5)  # fmt: skip
    assert "yes (type not asked)</td><td>10</td><td>40% (n=25)</td>" in page
    assert "None, CPU only</td><td>10</td><td>40% (n=25)</td>" in page  # old "no" and new "none"
    assert "AMD (AMF, VAAPI)</td><td>5</td><td>20% (n=25)</td>" in page


def test_setup_values_are_escaped():
    page = build([{"install_tier": "<script>x</script>", "ram": '"><svg onload=1>'}])
    assert "<script" not in page
    assert "<svg" not in page
    assert "&lt;script&gt;" in page


def test_the_report_says_everything_is_self_reported():
    page = build(SAMPLE)
    assert "self-reported" in page.lower()
    assert "less trustworthy" not in page


def test_the_report_forbids_everything_but_its_own_style():
    page = build(SAMPLE)
    assert (
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">"
    ) in page


def test_the_export_quote_is_dropped_for_display_and_the_text_stays_escaped():
    page = build([{"liked_most": '\'=HYPERLINK("http://x")<b>'}])
    assert "=HYPERLINK(&quot;http://x&quot;)&lt;b&gt;" in page
    assert "'=HYPERLINK" not in page and "&#x27;=HYPERLINK" not in page


def test_the_export_prefixes_every_answer_and_a_real_leading_quote_survives():
    page = build([{"liked_most": "''tis fine", "hurdles": "'plain"}])  # as export_csv writes them
    assert "&#x27;tis fine" in page
    assert "<p>plain</p>" in page


def test_every_field_the_export_neutralises_is_unquoted_for_display():
    page = build([{"version": "'-1.0", "source": "app", "interface": "gui",
                   "install_tier": "'=x", "features": "'+period"}])  # fmt: skip
    assert "<td>-1.0</td>" in page
    assert "&#x27;-1.0" not in page and "&#x27;=x" not in page


def test_the_default_cap_matches_the_services_default():
    assert report.DEFAULT_DAILY_CAP == 2000


def test_a_day_that_reached_the_cap_is_flagged():
    rows = [{"day": "2026-01-01"}] * 3 + [{"day": "2026-01-02"}]
    parsed = report.parse_rows(io.StringIO(make_csv(rows)))
    page = report.render(parsed, daily_cap=3)
    assert "2026-01-01" in page.split("hit the cap")[1][:300]
    assert "likely bot-filled, consider discarding" in page
    assert "4 responses" in page
    assert "hit the cap" not in report.render(parsed, daily_cap=200)


def test_exclude_capped_days_drops_those_rows():
    rows = [{"day": "2026-01-01"}] * 3 + [{"day": "2026-01-02"}]
    parsed = report.parse_rows(io.StringIO(make_csv(rows)))
    page = report.render(parsed, daily_cap=3, exclude_capped_days=True)
    assert "1 response<" in page
    assert "excluded" in page


def test_main_takes_daily_cap_and_exclude_capped_days(tmp_path: Path):
    src = tmp_path / "in.csv"
    src.write_text(make_csv([{"day": "2026-01-01"}] * 2))
    out = tmp_path / "out.html"
    assert report.main([str(src), "-o", str(out), "--daily-cap", "2", "--exclude-capped-days"]) == 0
    assert "No responses yet" in out.read_text()
    assert report.main([str(src), "-o", str(out)]) == 0  # default cap 2000: nothing flagged
    assert "hit the cap" not in out.read_text()
