"""The brief reaches Flash, and the run says what it was asked for."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from immich_memories.audio.film_mood import FilmFacts, facts_for_render, read_plan
from immich_memories.audio.generators.base import GenerationRequest
from immich_memories.audio.generators.flash_backend import take_fields, worker_request
from immich_memories.audio.generators.flash_service import parse_take
from immich_memories.audio.genre_roster import GENRES
from immich_memories.audio.music_brief import (
    brief_for,
    film_brief,
    music_brief_note,
    record_brief,
)
from immich_memories.audio.music_pipeline import MusicPipeline
from immich_memories.config.loader import Config
from immich_memories.generate_music import music_evidence, resolve_music
from immich_memories.processing.assembly_config import AssemblyClip
from immich_memories.tracking import timing
from immich_memories.tracking.models import RunMetadata
from immich_memories.tracking.report import build_report
from immich_memories.tracking.report_privacy import ReportPrivacy
from tests.test_music_one_piece import RecordingGenerator, _photo_film

_PRIVATE = ("Casper", "Placeville", "asset-7", "Summer Album")


def _attempt(root: Path, memory_type: str = "trip", occasion: str | None = None) -> Path:
    carriers = [
        {
            "asset_id": f"asset-{n}",
            "kind": "still",
            "taken": f"2024-07-{n + 1:02d}T12:00:00",
            "story_episode": f"s{n // 8}",
            "story_weight": "dominant" if n // 8 == 1 else "minor",
            "seconds": 4,
        }
        for n in range(24)
    ]
    episode = {"episode": "s1", "weight": "dominant", "title": "Summer Album"}
    if occasion:
        episode["occasion"] = occasion
    plan = {
        "story": {
            "thesis": "Casper in Placeville",
            "episodes": [episode],
        },
        "carriers": carriers,
        "render_timing": {"policy": {"memory_type": memory_type}},
    }
    (root / "plan.private.json").write_text(json.dumps(plan))
    return root


def _clips() -> list[AssemblyClip]:
    return [
        AssemblyClip(Path(), 4.0, date="2024-07-01", asset_id=f"asset-{n}", is_photo=True)
        for n in range(24)
    ]


def _choices(tmp_path: Path):
    attempt = _attempt(tmp_path)
    facts = facts_for_render(_clips(), read_plan(attempt), memory_type="trip")
    return film_brief(facts, attempt, mood="happy")


def _film(tmp_path: Path):
    return _choices(tmp_path).draw(7)


def _request(tmp_path: Path, **kwargs) -> GenerationRequest:
    return GenerationRequest(
        prompt="happy", duration_seconds=96, output_dir=tmp_path, seed=7, **kwargs
    )


def test_flash_is_asked_for_the_briefs_genre_instruments_and_tempo(tmp_path):
    brief = _film(tmp_path)

    payload, _ = worker_request(
        _request(tmp_path, brief=brief), Path("/m"), _plan_stub(), tmp_path / "t.wav"
    )

    assert payload["caption"].startswith(f"{brief.style} instrumental")
    assert brief.instruments in payload["caption"]
    assert payload["bpm_band"] == list(brief.tempo_range)


def test_a_remake_of_the_same_cut_knows_what_it_played_last(tmp_path):
    attempt = tmp_path / "editorial-runs" / "key" / "attempts" / "one"
    attempt.mkdir(parents=True)
    before = _choices(attempt)
    first = before.draw(7)
    record_brief(first, attempt)

    again = _choices(attempt)

    assert dict(again.weights)[first.genre] < dict(before.weights)[first.genre]


def test_a_flash_service_accepts_every_genres_take(tmp_path):
    for genre in GENRES.values():
        brief = replace(_film(tmp_path), tempo_range=genre.tempo)
        fields, _ = take_fields(_request(tmp_path, brief=brief))

        assert parse_take(fields).fields()["bpm_band"] == list(genre.tempo)


@pytest.mark.parametrize(
    ("memory_type", "occasion", "theme"),
    [
        ("trip", None, "a summer trip"),
        ("special_day", "birthday", "a birthday"),
        ("monthly_highlights", None, "everyday summer life"),
        ("year_in_review", None, "a year looking back"),
    ],
)
def test_the_run_report_and_the_attempt_say_what_music_was_asked_for(
    tmp_path, memory_type, occasion, theme
):
    config = Config(tier="basic")
    config.cache.directory = str(tmp_path / "cache")
    attempt = _attempt(tmp_path, memory_type, occasion)
    _, mood, detail, facts = music_evidence(config, _clips(), attempt, memory_type)
    brief = film_brief(facts, attempt, mood=mood, detail=detail).draw(7)
    with timing.collecting() as collected:
        record_brief(brief, tmp_path)
    run = RunMetadata(run_id="run-1", created_at=datetime(2024, 8, 1))

    report = build_report(
        run, collected, privacy=ReportPrivacy(), diagnostics=collected.diagnostics
    )

    music = json.loads(report.json())["music"]
    assert music["chosen_by"] == "facts"
    assert music["theme"] == theme
    assert brief.genre_label in report.markdown()
    assert music["genre"] == brief.genre
    assert music["energy_curve"] == list(brief.energy_curve)
    assert brief.genre_label in music_brief_note(tmp_path)
    stored = (tmp_path / "music-brief.private.json").read_text() + json.dumps(music)
    assert not [word for word in _PRIVATE if word in stored]


def test_a_brief_needs_no_saved_plan():
    facts = facts_for_render(_clips(), None, memory_type="trip")

    assert facts == FilmFacts("trip", shots=24, month=7)
    assert film_brief(facts, None, mood="happy") == brief_for(facts, "happy")


def test_a_long_style_from_the_reader_still_fits_what_the_service_accepts(tmp_path):
    brief = replace(_film(tmp_path), style="very " * 2000)

    fields, _ = take_fields(_request(tmp_path, brief=brief))

    assert parse_take(fields).caption == fields["caption"]


def _plan_stub():
    from immich_memories.audio.generators.ace_step_model_choice import HostMemory, flash_plan

    return flash_plan(HostMemory(unified_gib=128.0, chip="Apple M5 Max"))


class _Follows(RecordingGenerator):
    """A generator that says it was asked for the brief, as Flash does."""

    async def generate(self, request, progress_callback=None):
        result = await super().generate(request, progress_callback)
        result.metadata["music_brief"] = request.brief is not None
        return result


async def _scored(generator, choices, tmp_path):
    async with MusicPipeline(generators=[generator]) as pipeline:
        made = await pipeline.generate_music_for_video(
            timeline=_photo_film(40, film_seconds=150.0),
            output_dir=tmp_path,
            num_versions=1,
            brief=choices,
        )
    return made.versions[0]


async def test_a_films_one_song_is_drawn_with_that_takes_seed(tmp_path):
    choices = _choices(tmp_path)
    flash = _Follows("Flash")

    made = await _scored(flash, choices, tmp_path / "out")

    (request,) = flash.requests
    assert request.brief == choices.draw(request.seed)
    assert made.brief == request.brief


async def test_a_backend_that_cannot_follow_a_brief_records_none(tmp_path):
    made = await _scored(RecordingGenerator("Old"), _choices(tmp_path), tmp_path / "out")

    assert made.brief is None


def test_a_films_music_is_asked_for_with_its_brief_and_recorded(tmp_path, monkeypatch):
    flash = _Follows("Flash")
    # WHY: the music model is the boundary; which hosts hold it is not under test.
    monkeypatch.setattr(
        "immich_memories.audio.music_pipeline._ace_step_generators", lambda _: ([flash], "")
    )
    # WHY: no configured music generator may reach a real one.
    monkeypatch.setattr("immich_memories.generate_music.ace_step_bundled_reason", lambda _: None)
    monkeypatch.setattr("immich_memories.audio.music_pipeline._stem_separator", lambda *_: None)
    config = Config(tier="basic")
    config.ace_step.enabled = True
    config.cache.directory = str(tmp_path / "cache")
    attempt = _attempt(tmp_path)

    selection = resolve_music(
        config,
        None,
        False,
        _clips(),
        tmp_path / "run",
        "trip",
        transition_overlap=0.5,
        editorial_attempt_dir=attempt,
        video_duration=60.0,
    )

    assert selection.path is not None
    assert flash.requests[0].brief.theme == "a summer trip"
    assert "a summer trip" in music_brief_note(attempt)
