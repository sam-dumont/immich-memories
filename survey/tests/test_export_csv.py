from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "survey_export_csv", Path(__file__).resolve().parent.parent / "scripts" / "export_csv.py"
)
export_csv = importlib.util.module_from_spec(_spec)
sys.modules["survey_export_csv"] = export_csv
_spec.loader.exec_module(export_csv)


@pytest.mark.parametrize("lead", ["=", "+", "-", "@", "\t", "\r"])
def test_formula_starts_get_a_leading_quote(lead):
    cell = f'{lead}HYPERLINK("http://evil.example","x")'
    assert export_csv.neutralise(cell) == "'" + cell


def test_formula_text_cannot_run_in_a_spreadsheet():
    assert export_csv.neutralise('=HYPERLINK("http://evil.example")').startswith("'=")


@pytest.mark.parametrize("cell", ["plain", "", "a=b", "1.1.2", None, True, 3])
def test_other_cells_pass_through(cell):
    assert export_csv.neutralise(cell) == cell


def test_lists_are_joined_then_neutralised():
    assert export_csv.cell(["=x", "y"]) == "'=x|y"


# M5: a spreadsheet in a `;` locale splits on `;`, so a formula can hide after one


FREE_TEXT = ["ok;=1+1", "'=SUM(1)", '=HYPERLINK("http://evil.example","x")', "'tis fine",
             "a\n=cmd|' /C calc'!A0", "tab\t=1+1", "plain", "x,=1+1", "-2+3"]  # fmt: skip


def export(rows):
    import io

    out = io.StringIO()
    export_csv.write_rows(out, rows)
    return out.getvalue()


def row(**texts):
    cells = dict.fromkeys(export_csv.COLUMNS, "")
    cells.update(id=1, day="2026-01-01", source="app", version="1.0.0", interface="gui",
                 uses_other_interface=False, uses_scheduler="no", features=["period"])  # fmt: skip
    cells.update(texts)
    return tuple(cells[c] for c in export_csv.COLUMNS)


def test_every_cell_is_quoted():
    text = export([row(liked_most="ok;=1+1")])
    assert text.splitlines()[0].startswith('"id","day"')
    assert '"\'ok;=1+1"' in text  # one field, however a locale splits on `;`


@pytest.mark.parametrize("answer", FREE_TEXT)
def test_every_free_text_cell_starts_with_a_quote_and_comes_back_whole(answer):
    import csv
    import io

    text = export([row(liked_most=answer, hurdles=answer)])
    cells = list(csv.DictReader(io.StringIO(text)))[0]
    assert cells["liked_most"] == "'" + answer == cells["hurdles"]
    assert cells["missed_most"] == ""  # an empty answer stays empty
    assert all(c.startswith("'") for c in (cells["liked_most"], cells["hurdles"]))


def test_the_report_reads_the_export_back_exactly(tmp_path):
    import io

    spec = importlib.util.spec_from_file_location(
        "survey_report_rt", Path(__file__).resolve().parent.parent / "scripts" / "report.py"
    )
    report = importlib.util.module_from_spec(spec)
    sys.modules["survey_report_rt"] = report
    spec.loader.exec_module(report)
    rows = [row(liked_most=a, missed_most=a) for a in FREE_TEXT]
    parsed = report.parse_rows(io.StringIO(export(rows)))
    assert [r.texts["liked_most"] for r in parsed] == FREE_TEXT  # a real leading quote survives


def test_other_cells_keep_the_formula_rule_and_empty_free_text_stays_empty():
    assert export_csv.free_text("") == ""
    assert export_csv.free_text("hello") == "'hello"
    assert export_csv.cell("-1.0") == "'-1.0"
