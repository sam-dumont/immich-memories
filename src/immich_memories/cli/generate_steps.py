"""Steps of `generate` that decide one thing each: flag checks, the film's path, its preset record.

The command itself reads its flags and runs these in order; each step here takes the values it
needs and answers, so the command reads as the order of the work.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Literal

from immich_memories.cli._date_resolution import BIRTHDAY_FLAG_FORMAT, resolve_date_range
from immich_memories.cli._helpers import print_error, print_info, print_success
from immich_memories.cli.unfinished_period import check_unfinished_period
from immich_memories.filename_builder import build_memory_output_path, normalize_output_path
from immich_memories.memory_types.date_builders import birthday_anchor, birthdays_params
from immich_memories.planning.auto_duration import (
    DURATION_FROM_DURATION_FLAG,
    DURATION_FROM_MATERIAL,
    DURATION_FROM_SHORT_FORM,
)
from immich_memories.timeperiod import DateRange


def refuse_contradictory_flags(
    memory_type: str | None,
    *,
    person_names: list[str],
    year: int | None,
    trip_index: int | None,
    all_trips: bool,
    near_date: str | None,
    years_back: int | None,
    birthday: str | None,
) -> None:
    """Stop on a flag the memory type cannot use, before anything is read from Immich."""
    refusal = None
    if memory_type in ("person_spotlight", "multi_person") and not person_names:
        refusal = f"--person is required with --memory-type {memory_type}"
    elif memory_type == "trip" and not year:
        refusal = "--year is required with --memory-type trip"
    elif (trip_index is not None or all_trips) and memory_type != "trip":
        refusal = "--trip-index and --all-trips require --memory-type trip"
    elif near_date and memory_type != "trip":
        refusal = "--near-date requires --memory-type trip"
    # With --birthday, --years-back makes the birthdays film: the party and
    # that many earlier birthdays, each ±1 day, instead of the year.
    elif years_back is not None and not birthday and memory_type not in ("on_this_day", "holiday"):
        refusal = "--years-back requires --birthday, or --memory-type on_this_day, or holiday"
    if refusal:
        print_error(refusal)
        sys.exit(1)


def film_output_path(
    output: str | None,
    *,
    from_album: str | None,
    output_dir: Path,
    container: Literal["mp4", "mov"],
    person_names: list[str],
    memory_type: str | None,
    date_range: DateRange,
    person_match: str,
    people_condition: Any,
    special_day: dict | None,
) -> Path:
    """Where the film is written: `--output`, else a name built from what the film is."""
    if output:
        return normalize_output_path(Path(output), container)
    if from_album:
        # A placeholder directory anchor; the album handler names the file.
        return output_dir / f"album.{container}"
    return build_memory_output_path(
        output_dir=output_dir,
        person_names=person_names,
        memory_type=memory_type,
        date_range=date_range,
        container=container,
        person_match=person_match,
        person_expression=people_condition,
        special_event_id=(special_day or {}).get("event_id"),
    )


def duration_source_of(*, duration_given: bool, short_form: str | None) -> str:
    """Which flag set the film's length: --duration, --short-form, or neither (the material)."""
    if duration_given:
        return DURATION_FROM_DURATION_FLAG
    if short_form is not None:
        return DURATION_FROM_SHORT_FORM
    return DURATION_FROM_MATERIAL


def people_memory_type(
    memory_type: str | None, person_names: list[str], people_condition: Any
) -> str | None:
    """A run naming people with no memory type is a people memory."""
    if memory_type is not None or not person_names:
        return memory_type
    # An explicit grouped condition keeps its supported route even
    # when it contains just one distinct name.
    if people_condition is not None or len(person_names) > 1:
        return "multi_person"
    return "person_spotlight"


def birthday_window_from_immich(
    client,
    *,
    person_name: str,
    window: dict[str, Any],
    output: str | None,
    output_dir: Path,
    container: Literal["mp4", "mov"],
    person_names: list[str],
    person_match: str,
) -> tuple[str, DateRange, list[DateRange], Path | None]:
    """The bare `--birthday`: read the person's birth date from Immich and redo the window.

    The first resolution ran before the birthday was known and yielded a stand-in calendar
    year, so both the window and the file named after it are redone here. `window` holds the
    date flags `resolve_date_range` takes. The path is None when `--output` named the file.
    """
    found = client.get_person_by_name(person_name)
    try:
        anchor = birthday_anchor(found.birth_date if found else None, None, person_name=person_name)
    except ValueError as exc:
        print_error(str(exc))
        sys.exit(1)
    birthday = anchor.strftime(BIRTHDAY_FLAG_FORMAT)
    print_success("Using the birthday recorded in Immich")
    date_result = resolve_date_range(
        window["year"],
        window["start"],
        window["end"],
        window["period"],
        birthday,
        memory_type=window["memory_type"],
        season=window["season"],
        month=window["month"],
        hemisphere=window["hemisphere"],
        years_back=window["years_back"],
        on_this_day_target=window["on_this_day_target"],
    )
    if isinstance(date_result, list):
        date_ranges = date_result
        date_range = DateRange(start=date_ranges[-1].start, end=date_ranges[0].end)
    else:
        date_range = date_result
        date_ranges = [date_result]
    # The first check ran on the stand-in year; the real birthday year may still be running.
    check_unfinished_period(
        window["memory_type"], date_ranges, allowed=window["allow_unfinished_period"]
    )
    print_info(f"Memory window: {date_range.description}")
    output_path = None
    if not output:
        output_path = build_memory_output_path(
            output_dir=output_dir,
            person_names=person_names,
            memory_type=window["memory_type"],
            date_range=date_range,
            container=container,
            person_match=person_match,
        )
    return birthday, date_range, date_ranges, output_path


def memory_preset_record(
    *,
    special_day: dict | None,
    holiday_params: dict[str, Any],
    hemisphere: str,
    birthday: str | None,
    years_back: int | None,
    person_names: list[str],
    run_people: Any,
    person_match: str,
    window_record: dict[str, Any],
    accounts: dict[str, Any],
    people_condition: Any,
    resolved_people_condition: Any,
) -> dict[str, Any]:
    """The preset parameters the run records: what the film was asked to be about."""
    record: dict[str, Any] = {
        **(special_day or {}),
        **holiday_params,
        "hemisphere": hemisphere,
        "birthday": bool(birthday),
        **birthdays_params(birthday, years_back),
        "person_names": person_names,
        "person_display_names": run_people.display_names,
        "person_match": person_match,
        **window_record,
        **accounts,
    }
    if people_condition is not None:
        record["person_expression"] = people_condition.to_dict()
    if resolved_people_condition is not None:
        record["person_condition_resolved"] = resolved_people_condition.to_dict()
    record["face_accounts"] = dict(run_people.face_accounts)
    return record
