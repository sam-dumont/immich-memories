"""The single-decision steps `generate` runs before it reads Immich."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from immich_memories.cli.generate_steps import (
    birthday_window_from_immich,
    duration_source_of,
    film_output_path,
    memory_preset_record,
    people_memory_type,
    refuse_contradictory_flags,
)
from immich_memories.planning.auto_duration import (
    DURATION_FROM_DURATION_FLAG,
    DURATION_FROM_MATERIAL,
    DURATION_FROM_SHORT_FORM,
)
from immich_memories.timeperiod import calendar_year

FLAGS = {
    "person_names": [],
    "year": 2024,
    "trip_index": None,
    "all_trips": False,
    "near_date": None,
    "years_back": None,
    "birthday": None,
}


@pytest.mark.parametrize(
    ("memory_type", "changed", "said"),
    [
        ("person_spotlight", {}, "--person is required with --memory-type person_spotlight"),
        ("trip", {"year": None}, "--year is required with --memory-type trip"),
        ("year_in_review", {"all_trips": True}, "--trip-index and --all-trips require"),
        ("year_in_review", {"near_date": "2024-07-01"}, "--near-date requires"),
        ("year_in_review", {"years_back": 3}, "--years-back requires --birthday"),
    ],
)
def test_a_flag_the_memory_type_cannot_use_stops_the_run(memory_type, changed, said, capsys):
    with pytest.raises(SystemExit) as stop:
        refuse_contradictory_flags(memory_type, **(FLAGS | changed))

    assert stop.value.code == 1
    assert said in capsys.readouterr().out.replace("\n", " ")


@pytest.mark.parametrize(
    ("memory_type", "changed"),
    [
        ("trip", {"all_trips": True}),
        ("on_this_day", {"years_back": 3}),
        ("year_in_review", {"years_back": 3, "birthday": "02-07"}),
        ("multi_person", {"person_names": ["A", "B"]}),
    ],
)
def test_flags_that_fit_the_memory_type_pass(memory_type, changed):
    refuse_contradictory_flags(memory_type, **(FLAGS | changed))


def test_the_duration_comes_from_the_flag_then_the_short_form_then_the_material():
    assert duration_source_of(duration_given=True, short_form="reel") == DURATION_FROM_DURATION_FLAG
    assert duration_source_of(duration_given=False, short_form="reel") == DURATION_FROM_SHORT_FORM
    assert duration_source_of(duration_given=False, short_form=None) == DURATION_FROM_MATERIAL


def test_people_with_no_memory_type_make_a_people_memory():
    assert people_memory_type(None, ["A"], None) == "person_spotlight"
    assert people_memory_type(None, ["A", "B"], None) == "multi_person"
    assert people_memory_type(None, ["A"], object()) == "multi_person"
    assert people_memory_type(None, [], None) is None
    assert people_memory_type("trip", ["A"], None) == "trip"


def test_the_film_path_is_the_output_flag_else_an_album_anchor(tmp_path):
    common = {
        "output_dir": tmp_path,
        "container": "mp4",
        "person_names": [],
        "memory_type": None,
        "date_range": calendar_year(2024),
        "person_match": "any",
        "people_condition": None,
        "special_day": None,
    }

    named = film_output_path(str(tmp_path / "film.mov"), from_album=None, **common)
    album = film_output_path(None, from_album="Trip", **common)

    assert named == Path(tmp_path / "film.mp4")
    assert album == tmp_path / "album.mp4"


def test_the_preset_record_names_the_people_condition_only_when_there_is_one():
    people = SimpleNamespace(display_names=["A"], face_accounts={"primary": "f1"})
    condition = SimpleNamespace(to_dict=lambda: {"any": ["A"]})
    common = {
        "special_day": None,
        "holiday_params": {},
        "hemisphere": "north",
        "birthday": None,
        "years_back": None,
        "person_names": ["A"],
        "run_people": people,
        "person_match": "any",
        "window_record": {},
        "accounts": {},
    }

    bare = memory_preset_record(people_condition=None, resolved_people_condition=None, **common)
    grouped = memory_preset_record(
        people_condition=condition, resolved_people_condition=condition, **common
    )

    assert "person_expression" not in bare
    assert grouped["person_expression"] == {"any": ["A"]}
    assert grouped["person_condition_resolved"] == {"any": ["A"]}
    assert list(grouped)[-1] == "face_accounts"
    assert bare["face_accounts"] == {"primary": "f1"}


def _birthday_window(client, tmp_path, output=None):
    window = {
        "year": 2024,
        "start": None,
        "end": None,
        "period": None,
        "memory_type": None,
        "season": None,
        "month": None,
        "hemisphere": "north",
        "years_back": None,
        "on_this_day_target": None,
        "allow_unfinished_period": False,
    }
    return birthday_window_from_immich(
        client,
        person_name="Riley",
        window=window,
        output=output,
        output_dir=tmp_path,
        container="mp4",
        person_names=["Riley"],
        person_match="any",
    )


def test_a_bare_birthday_reads_the_birth_date_from_immich_and_renames_the_film(tmp_path):
    # WHY: Immich is the boundary; only the person lookup is read.
    client = MagicMock()
    client.get_person_by_name.return_value = SimpleNamespace(birth_date=date(2019, 2, 7))

    birthday, window, windows, path = _birthday_window(client, tmp_path)
    _, _, _, kept = _birthday_window(client, tmp_path, output=str(tmp_path / "mine.mp4"))

    assert birthday == "02-07"
    assert window.end.date() == date(2024, 2, 7)
    assert windows == [window]
    assert path is not None and path.parent == tmp_path
    assert kept is None


def test_a_bare_birthday_with_no_birth_date_in_immich_stops(tmp_path, capsys):
    # WHY: Immich is the boundary; the person has no birth date there.
    client = MagicMock()
    client.get_person_by_name.return_value = SimpleNamespace(birth_date=None)

    with pytest.raises(SystemExit):
        _birthday_window(client, tmp_path)

    assert "has no birth date" in capsys.readouterr().out.replace("\n", " ")
