"""Automation's reasons are English in the terminal and translatable everywhere else."""

from __future__ import annotations

import ast
import re
from datetime import date
from pathlib import Path

from immich_memories.automation.calendar_detectors import MonthlyDetector
from immich_memories.automation.candidates import _FILM_LABELS, guarded_detector
from immich_memories.automation.failure_backoff import backoff_label
from immich_memories.automation.models import DECLINED_REASON, INTERRUPTED_REASON
from immich_memories.automation.models import NO_ELIGIBLE_CANDIDATES as NOTHING_ELIGIBLE
from immich_memories.automation.reasons import Day, because, named
from immich_memories.automation.season_holiday_detectors import _SEASON_LABELS
from immich_memories.config.loader import Config
from immich_memories.memory_types.date_builders import _NAMES
from immich_memories.web.suggestions import reason_text

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "web/src/lib/reasons.ts"


def _registered(path: Path) -> set[str]:
    return {text for _, text in re.findall(r"N_\((['\"])(.*?)\1\)", path.read_text())}


def _templates() -> set[str]:
    """Every template the automation package hands to `because()`; each must be a literal."""
    found = set()
    for path in (ROOT / "src/immich_memories/automation").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "because":
                template = node.args[0]
                assert isinstance(template, ast.Constant), (path.name, node.lineno)
                found.add(template.value)
    return found


def test_the_client_registers_every_reason_automation_can_give():
    fixed = {DECLINED_REASON, INTERRUPTED_REASON, NOTHING_ELIGIBLE, *_NAMES.values()}

    assert _templates() | fixed <= _registered(CLIENT)


def test_the_client_registers_no_reason_that_is_gone():
    source = CLIENT.read_text().split("these.\n", 1)[1].split("// The holidays", 1)[0]
    listed = {text for _, text in re.findall(r"N_\((['\"])(.*?)\1\)", source)}

    assert listed == _templates()


def test_every_name_inside_a_reason_is_a_label_the_interface_already_has():
    labels = _registered(ROOT / "web/src/lib/labels.ts") | _registered(
        ROOT / "web/src/routes/create/+page.svelte"
    )

    assert {*_FILM_LABELS.values(), *_SEASON_LABELS.values()} <= labels


def test_a_reason_reads_in_english_and_keeps_what_it_was_made_from():
    reason = because(
        "No special day film of {day} yet: it waits for {holiday}",
        day=Day(date(2021, 12, 25)),
        holiday=named("Christmas"),
    )

    assert reason == "No special day film of 2021-12-25 yet: it waits for Christmas"
    assert reason_text(reason).model_dump(mode="json") == {
        "template": "No special day film of {day} yet: it waits for {holiday}",
        "params": {
            "day": {"day": "2021-12-25", "style": "date"},
            "holiday": [{"template": "Christmas", "params": {}}],
        },
    }


def test_several_reasons_in_one_read_as_a_list():
    reason = because("No album film: {reasons}", reasons=(because("a"), because("b")))

    assert reason == "No album film: a; b"
    assert [part.template for part in reason_text(reason).params["reasons"]] == ["a", "b"]


def test_a_name_is_never_read_as_a_template():
    assert because("Saved group '{group}'", group="{count}") == "Saved group '{count}'"
    assert reason_text(named("{odd} name")).model_dump() == {
        "template": "{odd} name",
        "params": {},
    }


def test_a_month_is_sent_as_a_date_to_write_in_any_language():
    assert str(Day(date(2025, 7, 1), "month")) == "July 2025"
    assert str(Day(date(2025, 7, 1), "month_name")) == "July"
    assert str(Day(date(2025, 7, 4), "day_of_year")) == "4 July"


def test_a_detector_that_breaks_names_its_film_as_the_interface_does():
    notes: list[str] = []

    def broken():
        raise ValueError

    guarded_detector("missed month", notes, broken, [])

    assert notes == ["No missed month film: its detector failed (ValueError)"]
    assert reason_text(notes[0]).params["kind"][0].template == "Missed month"


def test_a_waiting_film_is_named_by_its_type_and_dates():
    sent = reason_text(backoff_label("special_day:2021-12-25:2021-12-25::4y"))

    assert sent.template == "{film}: {start} to {end}"
    assert sent.params["film"][0].template == "Special day"


def test_a_candidate_carries_its_count_into_the_translation():
    found = MonthlyDetector().detect({"2030-05": 80}, [], set(), Config(), date(2030, 6, 10))

    assert found[0].reason == "80 assets, most recent month"
    assert reason_text(found[0].reason).model_dump() == {
        "template": "{count} assets, most recent month",
        "params": {"count": 80},
    }
