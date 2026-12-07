"""Discovery names the events of a year together, and saves a year once."""

from __future__ import annotations

import threading
from collections import Counter
from datetime import date
from types import SimpleNamespace

from immich_memories.automation.special_day_scan import scan_year
from immich_memories.config.models.llm import LLMConfig
from tests.test_special_day_occasions import _HOME, _a_race


def _race_days(count):
    return [p for n in range(count) for p in _a_race(date(2021, 1 + n // 3, 3 + (n % 3) * 9))]


def _llm(concurrency):
    return LLMConfig(
        enabled=True,
        base_url="https://api.openai.com/v1",
        provider="openai",
        model="test-reader",
        reader_concurrency=concurrency,
    )


def _scan(monkeypatch, concurrency, *, barrier=None):
    """One scan whose event titles can be held until several events are asking at once."""
    seen = Counter[str]()
    active = 0
    most = 0
    lock = threading.Lock()

    def ask(prompt, *_args, **_kwargs):
        nonlocal active, most
        with lock:
            active += 1
            most = max(most, active)
        if barrier is not None:
            try:
                barrier.wait(timeout=2)
            except threading.BrokenBarrierError:
                pass
        with lock:
            seen["asked"] += 1
            active -= 1
        return '{"event": "yes", "title": "Course cycliste"}'

    # WHY: the event title is the one outside call; the scan, its reader pool and order are real.
    monkeypatch.setattr("immich_memories.analysis.special_days.event_title._ask", ask)
    found = scan_year(_race_days(8), llm_config=_llm(concurrency), home=_HOME)
    return found, most, seen["asked"]


def test_the_events_of_a_year_are_named_together_and_come_back_in_the_same_order(monkeypatch):
    serial, serial_most, serial_asked = _scan(monkeypatch, 1)
    together, most, asked = _scan(monkeypatch, 4, barrier=threading.Barrier(4))

    assert serial_most == 1
    assert most == 4
    assert asked == serial_asked == 8
    assert together == serial
    assert [d.day for d in together] == sorted(d.day for d in together)


def test_a_year_is_saved_once_with_its_days_and_its_marker(monkeypatch):
    from immich_memories.cli import special_days_cmd

    days = [
        SimpleNamespace(day=date(2021, 1, n), judged=True, title=f"Day {n}", what="")
        for n in range(1, 6)
    ]
    saved: list[list[dict]] = []
    monkeypatch.setattr(special_days_cmd, "save_catalogue", lambda rows: saved.append(list(rows)))
    monkeypatch.setattr(special_days_cmd, "record_for", lambda day: {"day": day.day.isoformat()})
    monkeypatch.setattr(
        "immich_memories.automation.special_day_scan.scan_year", lambda *_a, **_k: days
    )
    monkeypatch.setattr(
        "immich_memories.analysis.preparation.prepared_captions.prepared_captions",
        lambda *_a: {},
    )
    monkeypatch.setattr("immich_memories.cache.judgment_cache.judgment_bank", lambda _c: None)
    monkeypatch.setattr("immich_memories.home_country.home_country", lambda _c: "BE")
    monkeypatch.setattr(special_days_cmd, "_close_family_births", dict)
    config = SimpleNamespace(
        llm=SimpleNamespace(model="m"),
        analysis=None,
        trips=None,
        photos=SimpleNamespace(duration=4.0),
        editorial=SimpleNamespace(resolve_reader=lambda _m: "rules"),
        automation=SimpleNamespace(special_days_per_year=6, extra_holidays=[]),
        title_screens=SimpleNamespace(locale="en", use_first_name_only=True),
    )
    found: list[dict] = [{"scanned": 2020}]

    special_days_cmd._scan_one_year(2021, [SimpleNamespace(id="a")], found, (), None, config)

    assert len(saved) == 1
    assert saved[0] == [
        {"scanned": 2020},
        *({"day": f"2021-01-0{n}"} for n in range(1, 6)),
        {"scanned": 2021},
    ]
