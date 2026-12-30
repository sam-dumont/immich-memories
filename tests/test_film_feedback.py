"""Marks on a finished film, and the text somebody can share about them."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner

from immich_memories.analysis.dynamic.saved import DYNAMIC_PLAN_FILE
from immich_memories.analysis.dynamic.units import (
    GROUP,
    JOIN,
    SHOT,
    DynamicPlan,
    Picture,
    Unit,
    plan_record,
)
from immich_memories.cli import main
from immich_memories.db import open_store
from immich_memories.generate_dynamic import drawn_effects
from immich_memories.operations import feedback_text as feedback_text_module
from immich_memories.operations.feedback_marks import (
    MarkRefused,
    mark_film,
    read_marks,
    remove_mark,
)
from immich_memories.operations.feedback_text import feedback_text
from immich_memories.operations.film_parts import film_view
from immich_memories.operations.run_index import record_run_attempt
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.processing.drawn_joins import DrawnJoin
from immich_memories.processing.film_timeline import film_parts, lay_out
from immich_memories.processing.unit_moments import UnitMoments
from immich_memories.tracking import RunTracker
from immich_memories.tracking.report_service import report_for_run
from immich_memories.tracking.span_store import SpanStore
from immich_memories.tracking.timing import Collector

START = datetime(2031, 5, 4, 9, 0, tzinfo=UTC)
SETTINGS = {"effects": {"enabled": True, "themes": True, "heavy": False}, "scale_mode": "faces"}


def _row(number: int, *, video: bool = False, hours: float = 0.0, **more) -> dict:
    return {
        "asset_id": f"asset-{number}",
        "taken": (START + timedelta(hours=hours)).isoformat(),
        "kind": "video" if video else "still",
        "seconds": 3.0,
        "story_episode": "story-1",
        "story_role": "central",
        "story_weight": "major",
        "standing": 2,
        "favourite": False,
        "moment_alternatives": [],
        "depicted_moment": f"moment-{number}",
    } | more


ROWS = [
    _row(1, hours=0),
    _row(2, hours=1, moment_alternatives=["x", "y"], favourite=True),
    _row(3, hours=1.1, depicted_moment="moment-2", seconds=6.0),
    _row(4, hours=30, video=True, speech_regions=[[0, 1]], start_time=6.0, raw_seconds=12.0),
]
PARTS = [
    {"key": "", "start": 0.0, "seconds": 3.0, "card": True, "title": True, "join": "cut"},
    {"key": "asset-1", "start": 3.0, "seconds": 3.0, "shots": ["asset-1"], "join": "whip"},
    {
        "key": "asset-2",
        "start": 6.0,
        "seconds": 5.0,
        "shots": ["asset-2"],
        "join": "fade",
        "unit": {"pictures": 2},
    },
    {"key": "asset-3", "start": 11.0, "seconds": 6.0, "shots": ["asset-3"], "join": "dip"},
    {"key": "", "start": 17.0, "seconds": 4.0, "card": True, "map": True, "join": "dip"},
    {
        "key": "asset-4",
        "start": 21.0,
        "seconds": 3.0,
        "shots": ["asset-4"],
        "join": "cut",
        "unit": {"pictures": 1},
    },
    {"key": "", "start": 24.0, "seconds": 2.5, "card": True},
]
UNITS = (
    Unit(GROUP, (Picture("asset-2"), Picture("extra-1", role="extra")), effect="wall"),
    Unit(SHOT, (Picture("asset-4"),), effect="speed-ramp"),
)


def _film(
    tmp_path: Path, *, rows=ROWS, parts=PARTS, units=UNITS, memory_type="trip", **diagnostics
):
    """A finished film of four shots, as a run leaves it in the store and its folder."""
    tracker = RunTracker(capture_system=False)
    tracker.start_run(memory_type=memory_type)
    attempt = tmp_path / "attempt"
    attempt.mkdir(exist_ok=True)
    plan = {"carriers": rows, "story": {"episodes": [{"episode": "story-1", "title": "T"}]}}
    (attempt / "plan.private.json").write_text(json.dumps(plan))
    dynamic = plan_record(DynamicPlan(units=units, seed=1, beat_seconds=0.5))
    (attempt / DYNAMIC_PLAN_FILE).write_text(json.dumps(dynamic))
    if parts:
        tracker.record_shot_times(
            {key: (p["start"], p["seconds"]) for p in parts for key in p.get("shots", ())}
        )
    tracker.complete_run(output_path=tmp_path / "film.mp4")
    store = open_store()
    record_run_attempt(tracker.run_id, attempt, tmp_path / "film.mp4", store=store)
    record = {"version": "1.3.0rc1", "film_settings": SETTINGS} | diagnostics
    if parts:
        record["film_parts"] = parts
    SpanStore(store).save(tracker.run_id, Collector(), **record)
    return store, tracker.run_id


def test_the_film_notes_what_it_played_and_how_it_joined():
    title = AssemblyClip(Path("t"), 3.0, asset_id="title_screen", is_title_screen=True)
    place = replace(title, asset_id="location_Brookhaven", shows_map=True)
    one = AssemblyClip(Path("1"), 4.0, asset_id="a", drawn_join=DrawnJoin("whip", "b"))
    two = AssemblyClip(Path("2"), 4.0, asset_id="b")
    two = replace(two, cells=(two, replace(two, asset_id="c")))
    extra = AssemblyClip(Path("3"), 2.0, asset_id="unit-x", extra=True, moments=UnitMoments())

    parts = film_parts([title, one, two, extra], ["fade", "cut", "cut"], 0.5, 30, {"unit-x": 7})

    assert [(p["key"], p["start"], p["join"]) for p in parts] == [
        ("", 0.0, "fade"),
        ("a", 2.5, "whip"),
        ("b", 6.5, "cut"),
        ("unit-x", 10.5, None),
    ]
    assert [p["unit"] for p in parts] == [None, None, None, {"pictures": 7}]
    assert parts[0]["title"] and parts[2]["shots"] == ["b", "c"] and parts[3]["shots"] == []
    noted = film_parts([place], [], 0.5)
    assert noted[0]["map"] and "Brookhaven" not in str(noted)
    assert lay_out([title, one, two, extra], ["fade", "cut", "cut"], 0.5, 30)[0]["a"] == (2.5, 4.0)


def test_a_picture_is_marked_by_its_number_or_by_its_time(tmp_path):
    store, run_id = _film(tmp_path)

    mark_film(store, run_id, what="picture", because="looks-like-another", at="3")
    mark_film(store, run_id, what="picture", because="nice", at="0:07")

    assert [(m.what, m.because, m.asset_id) for m in read_marks(store, run_id)] == [
        ("picture", "looks-like-another", "asset-3"),
        ("picture", "nice", "asset-2"),
    ]


def test_the_shared_text_says_why_the_app_chose_it_and_what_it_drew(tmp_path):
    store, run_id = _film(tmp_path, music={"genre": "bossa-nova"})
    mark_film(store, run_id, what="picture", because="looks-like-another", at="3")
    mark_film(store, run_id, what="join", because="too-busy", at="1")
    mark_film(store, run_id, what="group", because="nice", at="2")
    mark_film(store, run_id, what="ramp", because="too-fast", at="4")
    mark_film(store, run_id, what="map", because="wrong", at="0:18")
    mark_film(store, run_id, what="title", because="nice")
    mark_film(store, run_id, what="music", because="nice")
    mark_film(store, run_id, what="missing", at="2")

    text = feedback_text(film_view(store, run_id), read_marks(store, run_id))

    assert "Immich Memories film feedback, 1.3.0rc1" in text
    assert "Film: trip, 0:26, 4 shots (3 photos, 1 video), 1 starred" in text
    assert "Effects: on, themes on, heavy off; drawn: " in text
    assert "1. Picture 3 of 4 at 0:11, photo: looks-like-another" in text
    assert "why: weight major, role central, worth 2 (film 2), starred no" in text
    assert "film: 6.0 s (photos here 5.0 s), same moment as 2" in text
    assert "drawn: alone, fade before, dip after" in text
    assert "2. Join after 1 at 0:06: too-busy\n   drawn: whip, photo to group, same day" in text
    assert "3. Group with 2 at 0:06: nice\n   drawn: wall, 2 pictures, 5.0 s" in text
    assert "4. Ramp in 4 at 0:21: too-fast\n   drawn: speed-ramp" in text
    assert "starred no, speech yes, music in it no, plays 25% of it, from 50%" in text
    assert "5. Map at 0:17: wrong" in text
    assert "6. Title: nice" in text
    assert "7. Music: nice" in text
    assert "8. Missing around 2 at 0:06" in text


@pytest.mark.parametrize(
    ("asked", "says"),
    [
        ({"what": "picture", "because": "too-busy", "at": "1"}, "not-in-film"),
        ({"what": "picture", "because": "nice", "at": "9"}, "1 to 4"),
        ({"what": "picture", "because": "nice", "at": "soon"}, "1:23"),
        ({"what": "picture", "because": "nice"}, "number"),
        ({"what": "sky", "because": "nice", "at": "1"}, "picture"),
        ({"what": "group", "because": "nice", "at": "1"}, "group"),
        ({"what": "ramp", "because": "nice", "at": "1"}, "ramp"),
        ({"what": "picture", "because": "nice", "at": "9:59"}, "0:26"),
    ],
)
def test_a_mark_that_means_nothing_is_refused_with_what_would(tmp_path, asked, says):
    store, run_id = _film(tmp_path)
    with pytest.raises(MarkRefused, match=says):
        mark_film(store, run_id, **asked)
    assert read_marks(store, run_id) == ()


def test_a_film_without_its_parts_plan_or_effects_still_takes_marks(tmp_path):
    bare = [{"asset_id": f"asset-{n}", "taken": "", "kind": "still"} for n in (1, 2)]
    store, run_id = _film(tmp_path, rows=bare, parts=None, units=(), film_settings=None)
    mark_film(store, run_id, what="picture", because="other", at="2")
    mark_film(store, run_id, what="join", because="wrong", at="1")
    mark_film(store, run_id, what="map", because="wrong", at="0:01")

    text = feedback_text(film_view(store, run_id), read_marks(store, run_id))

    assert "Effects: not recorded" in text
    assert "Picture 2 of 2" in text and ": other" in text
    assert "drawn: not recorded" in text


def test_only_what_the_render_drew_is_named(tmp_path):
    """A wall that lost pictures shows fewer, and one that was left out leaves its shots plain,
    though its first shot goes by the same id."""
    wall = Unit(GROUP, (Picture("asset-1"), Picture("extra-9", role="extra")), effect="wall")
    whip, swing = (
        Unit(JOIN, (Picture(a), Picture(b)), effect=effect)
        for a, b, effect in (("asset-1", "asset-2", "whip"), ("asset-2", "asset-3", "swing"))
    )
    fewer = [p | {"unit": {"pictures": 5}} if p["key"] == "asset-2" else p for p in PARTS]
    store, run_id = _film(tmp_path, parts=fewer, units=(*UNITS, wall, whip, swing))
    mark_film(store, run_id, what="group", because="nice", at="2")
    with pytest.raises(MarkRefused, match="group"):
        mark_film(store, run_id, what="group", because="nice", at="1")

    text = feedback_text(film_view(store, run_id), read_marks(store, run_id))

    assert "drawn: speed-ramp 1, wall 1, whip 1; framing" in text
    assert "drawn: wall, 5 pictures" in text


def test_a_film_that_kept_no_parts_says_what_was_planned(tmp_path):
    store, run_id = _film(tmp_path, parts=None)
    for what, at in (("group", "2"), ("ramp", "4"), ("picture", "1")):
        mark_film(store, run_id, what=what, because="nice", at=at)

    text = feedback_text(film_view(store, run_id), read_marks(store, run_id))

    assert "planned: speed-ramp 1, wall 1; framing" in text
    assert "planned: wall, 2 pictures" in text and "planned: speed-ramp" in text
    assert "planned: alone; drawn: not recorded" in text


def test_the_text_has_a_word_for_every_effect_the_app_draws():
    assert drawn_effects() <= feedback_text_module._EFFECTS


def test_a_run_without_a_cut_takes_marks_on_the_whole_film_only(tmp_path):
    tracker = RunTracker(capture_system=False)
    tracker.start_run()
    tracker.complete_run(output_path=tmp_path / "film.mp4")
    store = open_store()
    SpanStore(store).save(tracker.run_id, Collector())

    mark_film(store, tracker.run_id, what="music", because="wrong")
    with pytest.raises(MarkRefused):
        mark_film(store, tracker.run_id, what="picture", because="nice", at="1")

    assert "1. Music: wrong" in feedback_text(
        film_view(store, tracker.run_id), read_marks(store, tracker.run_id)
    )


def test_a_mark_can_be_taken_back(tmp_path):
    store, run_id = _film(tmp_path)
    mark_film(store, run_id, what="music", because="nice")
    mark_film(store, run_id, what="title", because="wrong")
    remove_mark(store, run_id, 1)
    assert [m.what for m in read_marks(store, run_id)] == ["title"]
    with pytest.raises(MarkRefused):
        remove_mark(store, run_id, 5)


PRIVATE = {
    "name": "Marigold",
    "place": "Brookhaven",
    "caption": "Marigold blows candles",
    "date": "2031-05-04",
    "id": "3f2b1c9e-1111-4222-8333-444455556666",
    "path": "/Users/example/Films/marigold.mov",
    "address": "192.168.7.31",
    "latitude": "50.8466",
}
PLANTED = " ".join(PRIVATE.values())


def _planted(value):
    """The same data with every word replaced by private ones; numbers and shape stay."""
    if isinstance(value, dict):
        return {key: _planted(item) for key, item in value.items()} | {PLANTED: PLANTED}
    if isinstance(value, (list, tuple)):
        return [_planted(item) for item in value]
    return PLANTED if isinstance(value, str) else value


def _leaks(text: str) -> list[str]:
    return [word for word in (*PLANTED.split(), "2031", "example") if word in text]


@pytest.mark.feature("feedback.text")
def test_nothing_private_gets_into_the_text_whatever_field_holds_it(tmp_path):
    ids = {f"asset-{n}": f"{PRIVATE['id'][:-1]}{n}" for n in range(1, 5)}
    kept = {"taken", "kind", "asset_id"}
    rows = [
        {k: v if k in kept else _planted(v) for k, v in row.items()}
        | {"asset_id": ids[row["asset_id"]], "why": PLANTED, "line": PLANTED, PLANTED: PLANTED}
        for row in ROWS
    ]
    parts = [
        part
        | {"key": ids.get(part["key"], part["key"] + PLANTED), "join": PLANTED}
        | {"shots": [ids[key] for key in part.get("shots", ())]}
        for part in PARTS
    ]
    units = tuple(
        Unit(
            unit.kind,
            tuple(Picture(ids.get(p.asset_id, PLANTED), role=p.role) for p in unit.pictures),
            effect=PLANTED,
            options={PLANTED: PLANTED},
        )
        for unit in UNITS
    )
    # None of these words is in the run's redaction list: the text has to hold without it.
    store, run_id = _film(
        tmp_path,
        rows=rows,
        parts=parts,
        units=units,
        memory_type=PLANTED,
        version=PLANTED,
        install_method=PLANTED,
        film_settings=_planted(SETTINGS) | {"effects": {"enabled": PLANTED, PLANTED: True}},
        music=_planted({"genre": "x", "mood": "y"}),
    )
    for what, at in (
        ("picture", "3"),
        ("picture", "4"),
        ("join", "1"),
        ("group", "2"),
        ("ramp", "4"),
        ("map", "0:18"),
        ("title", None),
        ("music", None),
    ):
        mark_film(store, run_id, what=what, because="nice", at=at, note=PLANTED)
    mark_film(store, run_id, what="missing", at="2", note=PLANTED)

    text = feedback_text(film_view(store, run_id), read_marks(store, run_id))

    assert text.count("\n") > 20
    assert _leaks(text) == []
    data = json.dumps(report_for_run(store, _config(), run_id).data["feedback"])
    assert _leaks(data) == []


def _config():
    from immich_memories.config.loader import Config

    return Config()


def test_notes_stay_home_until_they_are_asked_for(tmp_path):
    store, run_id = _film(tmp_path)
    mark_film(store, run_id, what="missing", at="2", note="the red bike")

    without = report_for_run(store, _config(), run_id)
    included = report_for_run(store, _config(), run_id, include_notes=True)

    assert "red bike" not in without.markdown() + without.json()
    assert without.data["feedback"]["notes_left_out"] == 1
    assert 'note, as typed: "the red bike"' in included.markdown()


def test_the_report_only_gains_feedback_when_there_are_marks(tmp_path):
    from io import BytesIO
    from zipfile import ZipFile

    store, run_id = _film(tmp_path)
    before = report_for_run(store, _config(), run_id)
    assert "feedback" not in before.data and "film feedback" not in before.markdown()

    mark_film(store, run_id, what="music", because="nice")
    after = report_for_run(store, _config(), run_id)

    assert set(after.data) == set(before.data) | {"feedback"}
    assert after.markdown().startswith("## Immich Memories run report\n")
    assert "1. Music: nice" in after.markdown()
    with ZipFile(BytesIO(after.bundle())) as archive:
        assert "1. Music: nice" in archive.read("feedback.txt").decode()


@pytest.mark.feature("feedback.marks")
def test_the_command_marks_lists_and_takes_back(tmp_path):
    _, run_id = _film(tmp_path)
    run = CliRunner()

    listed = run.invoke(main, ["feedback", run_id])
    assert listed.exit_code == 0, listed.output
    assert "0:11" in listed.output

    marked = run.invoke(main, ["feedback", run_id, "--at", "3", "--because", "badly-cut"])
    assert marked.exit_code == 0, marked.output
    assert "1. Picture 3 of 4" in marked.output

    shared = run.invoke(main, ["report", run_id, "--feedback"])
    assert shared.exit_code == 0, shared.output
    assert shared.output.startswith("Immich Memories film feedback")
    assert "badly-cut" in shared.output

    assert run.invoke(main, ["feedback", run_id, "--undo", "1"]).exit_code == 0
    assert "No marks" in run.invoke(main, ["report", run_id, "--feedback"]).output
    refused = run.invoke(main, ["feedback", run_id, "--at", "3", "--because", "sideways"])
    assert refused.exit_code != 0 and "badly-cut" in refused.output


@pytest.mark.feature("feedback.text")
def test_including_notes_warns_before_anything_is_shared(tmp_path):
    store, run_id = _film(tmp_path)
    mark_film(store, run_id, what="music", because="other", note="too much flute")
    shared = CliRunner().invoke(main, ["report", run_id, "--feedback", "--include-notes"])
    assert "too much flute" in shared.stdout
    assert "as you typed them" in shared.stderr


def test_a_mark_without_a_what_is_about_the_picture_and_missing_needs_no_reason(tmp_path):
    store, run_id = _film(tmp_path)
    made = CliRunner().invoke(main, ["feedback", run_id, "--what", "missing", "--note", "the cake"])
    assert made.exit_code == 0, made.output
    assert [(m.what, m.because, m.note) for m in read_marks(store, run_id)] == [
        ("missing", "should-be-in", "the cake")
    ]


def test_the_run_page_marks_a_film_and_shows_all_that_would_be_shared(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from immich_memories.web import mount_web

    _, run_id = _film(tmp_path)
    app = FastAPI()
    mount_web(app)
    client = TestClient(app)
    path = f"/api/v1/runs/{run_id}/feedback"

    empty = client.get(path).json()
    assert empty["marks"] == [] and empty["text"] == ""
    assert "looks-like-another" in empty["reasons"]["picture"]

    asked = {"what": "picture", "because": "badly-cut", "at": "0:12", "note": "Marigold's head"}
    marked = client.post(path, json=asked).json()
    assert marked["marks"][0] | {"seconds": 0} == {
        "number": 1,
        "what": "picture",
        "because": "badly-cut",
        "seconds": 0,
        "note": "Marigold's head",
    }
    assert "Picture 3 of 4" in marked["text"] and "Marigold" not in marked["text"]
    assert "Marigold's head" in client.get(path + "?include_notes=true").json()["text"]

    refused = client.post(path, json=asked | {"because": "sideways"})
    assert refused.status_code == 422 and "badly-cut" in refused.json()["detail"]
    assert client.delete(f"{path}/9").status_code == 404
    assert client.delete(f"{path}/1").json()["marks"] == []
    assert client.get("/api/v1/runs/no-such-run/feedback").status_code == 404


def test_a_run_notes_which_effects_and_framing_it_was_asked_for():
    from immich_memories.tracking import timing
    from immich_memories.tracking.report_context import record_config

    config = _config()
    config.effects.enabled = True
    with timing.collecting() as collected:
        record_config(config, {"scale_mode": "crop"})
    noted = collected.diagnostics["film_settings"]
    assert noted["effects"]["enabled"] is True and noted["scale_mode"] == "crop"


def test_a_build_between_releases_keeps_its_version_without_what_a_packager_added(tmp_path):
    store, run_id = _film(tmp_path, version="1.3.0rc1.dev45+Marigold")
    text = feedback_text(film_view(store, run_id), ())
    assert text.startswith("Immich Memories film feedback, 1.3.0rc1.dev45\n")


def test_effects_that_were_off_say_only_that(tmp_path):
    off = {"effects": {"enabled": False, "themes": True, "heavy": True}}
    store, run_id = _film(tmp_path, units=(), film_settings=off)
    assert "Effects: off; drawn: none" in feedback_text(film_view(store, run_id), ())
