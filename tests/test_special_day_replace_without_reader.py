"""`discover-days --replace` with no text model keeps the rows it cannot judge again.

Without a model the scan names births and birthdays only (`special_day_scan.scan_year`), so a
replace that dropped every row of the period destroyed every event in it and said only how
many rows it replaced. Every name below is made up.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from click.testing import CliRunner

from immich_memories.analysis.special_days.occasion import Occasion
from immich_memories.automation.catalogue import load_catalogue, record_for, save_catalogue
from immich_memories.automation.special_day_scan import DiscoveredDay
from immich_memories.cli import main
from immich_memories.config.loader import Config

_BIRTHDAY = date(2025, 3, 11)
_PARTY = date(2025, 6, 14)
_RACE = date(2025, 9, 20)


def _found(day: date, title: str, occasion: Occasion | None) -> dict:
    return record_for(
        DiscoveredDay(
            day=day, title=title, subtitle="", what="", photos=40, window=None, occasion=occasion
        )
    )


def _catalogue() -> list[dict]:
    return [
        _found(date(2024, 5, 1), "Older year", Occasion("event")),
        _found(_PARTY, "Garden party", Occasion("event")),
        # A row from before occasions on the day the birthday is now found: the scan's row wins.
        _found(_BIRTHDAY, "Spring picnic", None),
        _found(_RACE, "Bike race", None),
        _found(date(2025, 10, 21), "Kit's birthday", Occasion("birthday", ("Kit Example",))),
        {"scanned": 2025},
        {"scanned": 2024},
    ]


def _replace(config: Config) -> str:
    birthday = DiscoveredDay(
        day=_BIRTHDAY,
        title="Pat's birthday",
        subtitle="",
        what="",
        photos=23,
        window=None,
        occasion=Occasion("birthday", ("Pat Example",)),
    )
    client = SimpleNamespace(get_current_user=lambda: SimpleNamespace(id="owner"))
    with (
        # WHY: the config the command reads from the user's home.
        patch("immich_memories.config.get_config", return_value=config),
        # WHY: Immich is the network boundary; the year's pictures come from the scan's fake.
        patch(
            "immich_memories.api.sync_client.SyncImmichClient",
            return_value=nullcontext(client),
        ),
        patch(
            "immich_memories.cli.special_days_cmd._year_of_assets",
            return_value=[SimpleNamespace(id="a", owner_id="owner")],
        ),
        # WHY: the scan reads pictures and the registry; its rules are tested on their own.
        patch("immich_memories.automation.special_day_scan.scan_year", return_value=[birthday]),
    ):
        result = CliRunner().invoke(
            main, ["discover-days", "--replace", "--since", "2025", "--until", "2025"]
        )
    assert result.exit_code == 0, result.output
    return result.output


def _titles() -> dict[str, str]:
    return {row["day"]: row["title"] for row in load_catalogue() if "day" in row}


def test_a_replace_with_no_model_keeps_the_events_it_cannot_judge_and_says_so() -> None:
    save_catalogue(_catalogue())

    output = _replace(Config())

    assert _titles() == {
        "2024-05-01": "Older year",
        "2025-06-14": "Garden party",
        "2025-09-20": "Bike race",
        "2025-03-11": "Pat's birthday",
    }
    assert "no text model: 3 event day(s) of 2025-2025 are kept as they were" in output


def test_a_replace_with_a_model_judges_every_row_again() -> None:
    save_catalogue(_catalogue())

    output = _replace(Config(tier="full", llm={"enabled": True, "model": "fixture"}))

    assert _titles() == {"2024-05-01": "Older year", "2025-03-11": "Pat's birthday"}
    assert "kept as they were" not in output


def test_a_replace_counts_days_so_kept_plus_found_is_the_catalogue() -> None:
    # The year markers are rows but no days: counted as kept, the sum came out a marker per
    # year above the catalogue it printed last (#3032).
    save_catalogue(_catalogue())

    output = _replace(Config(tier="full", llm={"enabled": True, "model": "fixture"}))

    assert "replacing the 4 special day(s) those years hold" in output
    assert "1 special day(s) outside the period are kept" in output
    assert "2 special days in the catalogue" in output


def test_a_replace_with_no_model_counts_the_days_it_keeps() -> None:
    save_catalogue(_catalogue())

    output = _replace(Config())

    assert "1 special day(s) outside the period are kept" in output
    assert "4 special days in the catalogue" in output
