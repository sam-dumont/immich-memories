"""The free-text section of `immich-memories report`: what went wrong, with nothing private.

Every name, place, printed word and caption here is invented, and each is the thing the report
must not carry.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from click.testing import CliRunner

from immich_memories.config.loader import Config
from immich_memories.config.models.editorial import EditorialConfig
from immich_memories.db import open_store
from immich_memories.free_text.handoff import film_for, refuse_unfinished
from immich_memories.free_text.lexicon import Lexicon
from immich_memories.free_text.library import LibraryPerson, LibraryPicture, LibraryView
from immich_memories.free_text.linking import WhenLink
from immich_memories.free_text.trace import (
    explain,
    save_picks,
    save_with_run,
    trace_record,
)
from immich_memories.free_text.translate import Ask, household_of, translate
from immich_memories.operations.run_index import record_run_attempt
from immich_memories.tracking.report_service import report_for_run
from immich_memories.tracking.run_observations import observe_run
from immich_memories.web.schemas import AskPreview
from tests.annotation_rows import add_rows
from tests.free_text.banked import QuestionAsker
from tests.test_revision_render import cut  # noqa: F401 - the saved-cut fixture

NAME, PLACE, PRINTED = "Quillamar", "Brackwater", "Thornfield"
CAPTION = "A cyclist in a Thornfield jersey waving beside the Quillamar farm gate"
REQUEST = f"{NAME} riding with the {PRINTED} club in {PLACE} since he was born"
BORN = "2012-03-04"
RIDER = LibraryPerson("p-rider", f"{NAME} Example", "son", date.fromisoformat(BORN))


def _picture(asset_id: str, at: datetime, caption: str, **fields: Any) -> LibraryPicture:
    return LibraryPicture(asset_id, at, "photo", caption=caption, **fields)


def _library() -> LibraryView:
    first = datetime(2021, 4, 3, 9, tzinfo=UTC)
    rides = [
        _picture(
            f"ride-{n}",
            first + timedelta(days=30 * n, minutes=10 * n),
            CAPTION,
            city=PLACE,
            country="Examplia",
            people=frozenset({"p-rider"}),
        )
        for n in range(14)
    ]
    return LibraryView(pictures=tuple(rides), people={"p-rider": RIDER}, sharpness_line=None)


class _Printed:
    # WHY: stands in for Immich's OCR search, a read of the server's text index.
    def pictures_reading(self, text: str) -> frozenset[str]:
        return frozenset({"ride-0", "ride-3"}) if text == PRINTED.lower() else frozenset()


ANSWERS: dict[str, Any] = {
    "Split the owner's request": {
        "who": [NAME.lower()],
        "when": ["since he was born"],
        "where": [f"in {PLACE.lower()}"],
        "what": [f"riding with the {PRINTED.lower()} club"],
    },
    "Does it give that time": {
        "reason": "banked",
        "is_age": False,
        "whose_age": RIDER.name,
        "age_from": 0,
        "age_to": 0,
    },
    "Give the date range": {"date_from": BORN, "date_to": None},
    "Which of these\nplaces": {
        "reason": "banked",
        "choice": "anywhere: the request does not tie the photos to a place",
    },
    "would be written on something": {"reason": "banked", "choices": [PRINTED.lower()]},
    "one single occasion": {"reason": "banked", "choice": "many occasions"},
    "name the main subject itself too": {"reason": "banked", "choices": []},
    "captions are written in English": {
        "reason": "banked",
        "english": f"riding with the {PRINTED.lower()} club",
    },
    "must mainly show": {"reason": "banked", "choices": ["cyclist"]},
}


def _asked(lexicon: Lexicon) -> Ask:
    view = _library()
    # WHY: stands in for the model server answering the translation's questions.
    asker = QuestionAsker(ANSWERS)
    return translate(
        REQUEST,
        view,
        household_of(view),
        lexicon,
        asker,
        today=date(2026, 9, 1),
        printed=_Printed(),
    )


def test_a_free_text_report_carries_the_trace_and_no_name_place_printed_word_or_caption(
    lexicon: Lexicon, tmp_path: Path
) -> None:
    store = open_store()
    asked = _asked(lexicon)
    film = film_for(asked, QuestionAsker(ANSWERS), events_on=lambda _day: [])
    trace = explain(asked, film=film)
    with observe_run(store, source="manual", capture_system=False) as tracker:
        record_run_attempt(tracker.run_id, tmp_path, "", store=store)
        save_with_run(asked, film, trace, people=_library().people)

    report = report_for_run(store, Config(), tracker.run_id)

    rendered = report.json() + report.markdown()
    assert "READING" in report.data["free_text"]["trace"]
    for private in (NAME, PLACE, PRINTED, CAPTION, BORN, "ride-0"):
        assert private.lower() not in rendered.lower()
    assert "the owner's son" in rendered
    assert "area A" in rendered
    assert "text-1" in rendered


def _film_run(lexicon: Lexicon, tmp_path: Path, **extra: object) -> str:
    store = open_store()
    asked = _asked(lexicon)
    film = film_for(asked, QuestionAsker(ANSWERS), events_on=lambda _day: [])
    record = trace_record(asked, film) | extra
    with observe_run(store, source="manual", capture_system=False) as tracker:
        record_run_attempt(tracker.run_id, tmp_path, "", store=store)
        trace = explain(asked, film=film)
        save_with_run(asked, film, trace, people=_library().people, record=record)
    return tracker.run_id


def test_the_report_carries_the_translation_record_the_preview_reads(
    lexicon: Lexicon, tmp_path: Path
) -> None:
    run_id = _film_run(lexicon, tmp_path)

    report = report_for_run(open_store(), Config(), run_id)

    translation = report.data["free_text"]["translation"]
    assert translation["pool"] == {"pictures": 2, "photos": 2, "videos": 0}
    assert [block["head"] for block in translation["blocks"]][:2] == ["READING", "WHO"]


def test_a_refused_period_reaches_the_preview_so_the_page_can_offer_the_override(
    lexicon: Lexicon,
) -> None:
    """#3185: the web panel offers "Make it anyway" only for this refusal, read from the record."""
    asked = _asked(lexicon)
    film = film_for(asked, QuestionAsker(ANSWERS), events_on=lambda _day: [])
    # A request for a year still running on the day it is asked.
    this_year = SimpleNamespace(
        translation=SimpleNamespace(when=WhenLink(date(2026, 1, 1), date(2026, 12, 31)))
    )
    today = date(2026, 9, 1)

    refused = refuse_unfinished(film, this_year, today=today, allowed=False)
    allowed = refuse_unfinished(film, this_year, today=today, allowed=True)

    preview = AskPreview.model_validate(trace_record(asked, refused))
    assert preview.film.route == "none"
    assert preview.unfinished_period is not None
    assert preview.unfinished_period.label == "2026-01-01 to 2026-12-31"
    assert preview.unfinished_period.ready_on == date(2027, 1, 3)
    assert trace_record(asked, allowed)["unfinished_period"] is None
    assert trace_record(asked, film)["unfinished_period"] is None


def test_a_preview_refused_for_a_period_not_over_says_not_yet(lexicon: Lexicon) -> None:
    """The verdict agrees with the refusal: a pool that fits is still no film until the period
    ends, so the page's badge and the trace say "not yet", never the pool's own verdict."""
    asked = _asked(lexicon)
    film = film_for(asked, QuestionAsker(ANSWERS), events_on=lambda _day: [])
    this_year = SimpleNamespace(
        translation=SimpleNamespace(when=WhenLink(date(2026, 1, 1), date(2026, 12, 31)))
    )
    today = date(2026, 9, 1)
    refused = refuse_unfinished(film, this_year, today=today, allowed=False)
    allowed = refuse_unfinished(film, this_year, today=today, allowed=True)

    # The pool fits: it is filmable, only not yet.
    assert asked.pool.verdict in {"possible", "thin"}
    record = trace_record(asked, refused)
    assert record["verdict"] == "not yet"
    verdict_lines = [block["lines"] for block in record["blocks"] if block["head"] == "VERDICT"]
    assert verdict_lines[0][0].startswith("not yet: ")
    # Made anyway, or never refused: the pool's own verdict stands.
    assert trace_record(asked, allowed)["verdict"] == asked.pool.verdict
    assert trace_record(asked, film)["verdict"] == asked.pool.verdict


def test_a_long_trace_is_pasted_whole_in_the_markdown(lexicon: Lexicon, tmp_path: Path) -> None:
    store = open_store()
    asked = _asked(lexicon)
    steps = "\n".join(f"         step {n}: kept 2 pictures" for n in range(200))
    with observe_run(store, source="manual", capture_system=False) as tracker:
        record_run_attempt(tracker.run_id, tmp_path, "", store=store)
        save_with_run(asked, None, f"{explain(asked)}\n{steps}", people=_library().people)

    markdown = report_for_run(store, Config(), tracker.run_id).markdown()

    assert "step 199: kept 2 pictures" in markdown
    assert NAME.lower() not in markdown.lower()


def test_no_person_or_asset_id_reaches_the_report_or_its_bundle(
    lexicon: Lexicon, tmp_path: Path
) -> None:
    import io
    import zipfile

    asset_id = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
    store = open_store()
    asked = _asked(lexicon)
    with observe_run(store, source="manual", capture_system=False) as tracker:
        record_run_attempt(tracker.run_id, tmp_path, "", store=store)
        # A line a later change might write with raw ids: the report still must not carry them.
        trace = f"{explain(asked)}\nWHO      {RIDER.person_id}\nPOOL     picked {asset_id}"
        save_with_run(asked, None, trace, people=_library().people)

    report = report_for_run(store, Config(), tracker.run_id)

    archive = zipfile.ZipFile(io.BytesIO(report.bundle()))
    shipped = [
        report.markdown(),
        report.json(),
        *map(bytes.decode, map(archive.read, archive.namelist())),
    ]
    assert "who:" in report.data["free_text"]["trace"]
    for text in shipped:
        assert RIDER.person_id not in text
        assert asset_id not in text


def test_a_block_the_translation_gains_later_is_redacted_like_the_rest(
    lexicon: Lexicon, tmp_path: Path
) -> None:
    rules = {"lines": [f"{NAME} Example at {PLACE}: {CAPTION}", f"born {BORN}"]}
    run_id = _film_run(lexicon, tmp_path, rules=rules)

    report = report_for_run(open_store(), Config(), run_id)

    rendered = report.json() + report.markdown()
    assert report.data["free_text"]["translation"]["rules"]["lines"]
    for private in (NAME, PLACE, PRINTED, BORN):
        assert private.lower() not in rendered.lower()


def _reported_run(lexicon: Lexicon, tmp_path: Path, *, picks: tuple[str, ...] = ()) -> str:
    store = open_store()
    asked = _asked(lexicon)
    with observe_run(store, source="manual", capture_system=False) as tracker:
        record_run_attempt(tracker.run_id, tmp_path, "", store=store)
        save_with_run(asked, None, explain(asked), people=_library().people)
        save_picks(picks)
    return tracker.run_id


def test_the_engines_picks_travel_as_hashed_ids_with_their_count(
    lexicon: Lexicon, tmp_path: Path
) -> None:
    run_id = _reported_run(lexicon, tmp_path, picks=("ride-0", "ride-3"))

    report = report_for_run(open_store(), Config(), run_id)

    section = report.data["free_text"]
    assert section["funnel"]["engine_picks"] == 2
    assert [pick[:3] for pick in section["picks"]] == ["id-", "id-"]
    assert "ride-3" not in report.json()


def test_the_clips_handed_to_generation_are_the_picks_the_run_keeps(
    lexicon: Lexicon, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from immich_memories.generate import GenerationParams, generate_memory
    from immich_memories.tracking import timing
    from tests.conftest import make_clip

    # WHY: the render itself (FFmpeg, Immich downloads) is not what this test is about.
    monkeypatch.setattr("immich_memories.generate._generate_memory_inner", lambda _p: tmp_path)
    asked = _asked(lexicon)
    clips = [make_clip("ride-0"), make_clip("ride-3")]
    with timing.collecting() as collected:
        save_with_run(asked, None, explain(asked))
        generate_memory(GenerationParams(clips=clips, output_path=tmp_path, config=Config()))

    assert collected.diagnostics["free_text"]["picks"] == ["ride-0", "ride-3"]


def _stored_captions() -> None:
    editorial = EditorialConfig()
    rides = _library().pictures
    add_rows(
        open_store(),
        "annotation_assets",
        *(
            {"asset_id": p.asset_id, "taken_at": p.taken_at.isoformat(), "media_kind": "photo"}
            for p in rides
        ),
    )
    add_rows(
        open_store(),
        "descriptions",
        *(
            {"asset_id": p.asset_id, "model": editorial.description_model, "text": p.caption}
            for p in rides
        ),
    )


def test_a_picture_marked_wrong_and_what_is_missing_are_kept_on_the_run_and_checked(
    lexicon: Lexicon, tmp_path: Path
) -> None:
    from immich_memories.cli import main

    _stored_captions()
    run_id = _reported_run(lexicon, tmp_path, picks=("ride-0", "ride-3"))

    marked = CliRunner().invoke(
        main, ["report", run_id, "--wrong", "ride-3", "--missing", "the farm gate", "--json"]
    )
    again = CliRunner().invoke(main, ["report", run_id, "--json"])

    assert marked.exit_code == 0, marked.output
    section = json.loads(marked.stdout)["free_text"]
    assert [(row["stage"], row["verdict"]) for row in section["flagged"]] == [
        ("printed text", "picked by the engine")
    ]
    assert section["missing"] == "the farm gate"
    assert section["missing_check"] == {
        "offered": [],
        "picked": [],
        "in_pool": ["farm", "gate"],
        "read": [],
    }
    assert "ride-3" not in marked.stdout
    kept = json.loads(again.stdout)["free_text"]
    assert (kept["missing"], kept["missing_check"]) == (
        section["missing"],
        section["missing_check"],
    )
    assert [row["stage"] for row in kept["flagged"]] == ["printed text"]


def test_a_cut_that_stops_before_rendering_keeps_its_picks_and_a_flagged_pick_shows_its_caption(
    lexicon: Lexicon, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#2141 and #2142: the cut is the reported run, so its picks and captions must be on it."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from immich_memories.cli import _pipeline_runner, main
    from immich_memories.config.loader import Config
    from immich_memories.processing.output_canvas import OutputCanvas
    from immich_memories.processing.timeline_budget import TimelinePlan
    from immich_memories.timeperiod import DateRange
    from tests.conftest import make_clip

    _stored_captions()
    store = open_store()
    asked = _asked(lexicon)
    # WHY: keeping the cut writes a run row of its own; the free-text record is what is under test.
    monkeypatch.setattr(_pipeline_runner, "_keep_cut_as_run", lambda *_a, **_k: None)
    with observe_run(store, source="manual", capture_system=False) as tracker:
        record_run_attempt(tracker.run_id, tmp_path, "", store=store)
        save_with_run(asked, None, explain(asked), people=_library().people)
        _pipeline_runner._finish_without_rendering(
            pipeline_result=SimpleNamespace(
                selected_clips=[make_clip("ride-0"), make_clip("ride-3")],
                clip_segments={},
                stats={},
            ),
            timeline_plan=TimelinePlan(
                target_duration=60.0,
                content_budget=50.0,
                title_budget=9.5,
                title_duration=3.5,
                ending_duration=4.0,
                divider_duration=2.0,
                max_dividers=0,
                transition_budget=4.0,
            ),
            assets=[],
            photo_assets=[],
            config=Config(),
            output_canvas=OutputCanvas(width=1920, height=1080, orientation="landscape"),
            output_path=tmp_path / "film.mp4",
            memory_type=None,
            date_range=DateRange(datetime(2021, 1, 1), datetime(2021, 12, 31, 23, 59, 59)),
            should_upload=False,
            album_name=None,
            music=None,
            no_music=True,
            progress=MagicMock(),
            task=None,
            title=None,
            subtitle=None,
            cut_run={},
        )
    run_id = tracker.run_id

    CliRunner().invoke(main, ["report", run_id, "--wrong", "ride-3"])
    result = CliRunner().invoke(main, ["report", run_id, "--json", "--include-flagged-captions"])

    assert result.exit_code == 0, result.output
    (row,) = json.loads(result.stdout)["free_text"]["flagged"]
    assert row["verdict"] == "picked by the engine"
    assert row["caption"]
    assert "Thornfield" not in row["caption"]  # the printed word stays redacted
    plain = CliRunner().invoke(main, ["report", run_id, "--json"])
    assert "caption" not in json.loads(plain.stdout)["free_text"]["flagged"][0]


def test_the_film_rendered_from_a_free_text_cut_reports_its_request_and_picks(
    lexicon: Lexicon,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cut,  # noqa: F811
) -> None:
    from dataclasses import replace

    from immich_memories.generate_saved_cut import CutRenderRequest, render_saved_cut
    from immich_memories.tracking import RunTracker
    from tests.test_generate_saved_cut import RUN

    params, attempt = cut
    cut_run = _film_run(lexicon, tmp_path)
    films: list[str] = []

    def render(_params):
        tracker = RunTracker(capture_system=False)
        tracker.start_run(source="manual")
        tracker.complete_run()
        films.append(tracker.run_id)
        return tmp_path / "film.mp4"

    # WHY: the render writes a film with FFmpeg; the run it records is what is under test.
    monkeypatch.setattr("immich_memories.generate._generate_memory_inner", render)
    render_saved_cut(
        config=params.config,
        client=None,
        run=replace(RUN, run_id=cut_run),
        attempt_dir=attempt,
        revision=None,
        request=CutRenderRequest(llm_title=False),
    )

    report = report_for_run(open_store(), Config(), films[0])

    section = report.data["free_text"]
    assert section["translation"]["pool"] == {"pictures": 2, "photos": 2, "videos": 0}
    assert section["funnel"]["engine_picks"] == len(params.clips)
    rendered = report.json() + report.markdown()
    for private in (NAME, PLACE, PRINTED, BORN):
        assert private.lower() not in rendered.lower()
