"""A film's effects on their way to the worker and back: the same film, whoever draws it."""

import json
import logging
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from pydantic import ValidationError

from conftest import WORKER_TOKEN, worker_app
from immich_memories import generate_dynamic
from immich_memories.analysis.dynamic.saved import DYNAMIC_PLAN_FILE
from immich_memories.analysis.dynamic.units import (
    DynamicPlan,
    Need,
    Passage,
    Picture,
    Unit,
    plan_record,
)
from immich_memories.config.unsupported import every_warning_said_again
from immich_memories.processing.assembly_config import (
    AssemblyClip,
    AssemblySettings,
    standalone_assembly_encoding_plan,
)
from immich_memories.processing.planned_clips import planned_clips
from immich_memories.processing.remote_render_effects import film_as_drawn
from immich_memories.processing.remote_render_plan import build_render_request, planned_cut
from immich_memories.processing.render_worker_abilities import (
    forget_abilities,
    remember_abilities,
)
from immich_memories.route_map.names import ROUTE_ABOVE, ROUTE_TILTED
from immich_memories.tracks.line import Line
from immich_memories.tracks.measuring import Source
from immich_memories.tracks.routes import FilmRoutes, RouteDay, RoutePiece, TrackPart
from immich_memories.tracks.rules import SportFamily

COUNT = 14
FIRST = datetime(2024, 2, 1, 12, tzinfo=UTC)
SHOTS = [str(UUID(int=n + 1)) for n in range(COUNT)]
EXTRAS = [str(UUID(int=n + 101)) for n in range(6)]
DAYS = [date(2024, 2, 4), date(2024, 2, 9)]
HOME = 50.123456
NEW = {
    "contract_version": 4,
    "effects": ["wall", "punch", ROUTE_TILTED, ROUTE_ABOVE],
    "effects_machine": "cpu",
}


@pytest.fixture(autouse=True)
def no_worker_is_known():
    forget_abilities()
    yield
    forget_abilities()


@pytest.fixture
def drawn(monkeypatch):
    """Every unit drawn: how each was asked for. Names in `breaks` can't be."""
    asked, breaks = [], set()

    def draw(unit, clips, _studio):
        asked.append(unit)
        if breaks & {unit.unit.key}:
            raise OSError("no such font")
        shown = clips[0] if clips else AssemblyClip(Path(), 1.0)
        return replace(shown, path=Path("wall.mp4"), duration=unit.seconds)

    # WHY: drawing needs FFmpeg and real files, which the feature tests have; this is about
    # which film is asked for, and which one is expected.
    monkeypatch.setattr(
        generate_dynamic, "_DRAWERS", {"wall": draw, ROUTE_TILTED: draw, ROUTE_ABOVE: draw}
    )
    monkeypatch.setattr(generate_dynamic, "check_plays", lambda _path, _seconds: None)
    monkeypatch.setattr(
        generate_dynamic, "picture_files", lambda params, ids, _directory: _files(params, ids)
    )
    return SimpleNamespace(asked=asked, breaks=breaks)


def _files(params, ids):
    if params.film_effects is None:
        return dict.fromkeys(ids)
    return {key: None for key in ids if key in params.film_effects.pictures}


def wall(*numbers, **fields):
    pictures = tuple(Picture(SHOTS[n]) for n in numbers)
    return Unit("group", pictures, "wall", needs=(Need(len(numbers), 16, 22),), **fields)


def faces(after: int) -> Unit:
    """A run of pictures the cut doesn't have: no shot of it gives the run a name."""
    pictures = tuple(Picture(key, "extra", taken_at="2024-02-10T12:00:00") for key in EXTRAS)
    needs = (Need(len(EXTRAS), 4, 6),)
    return Unit("run", pictures, "wall", at="after", anchor=SHOTS[after], needs=needs)


def route(day: date) -> Unit:
    options = {"day": day.isoformat()}
    beside = SHOTS[1], SHOTS[2]
    return Unit(
        "passage", (), ROUTE_TILTED, beside=beside, needs=(Need(0, 8, 12),), options=options
    )


def film(tmp_path, *units, passages=(), worker=True):
    """The parameters of a saved cut of fourteen photos of 4 s, one a day, with these effects."""
    from immich_memories.analysis.runtime.plan import EditorialSelection
    from immich_memories.api.models import Asset, VideoClipInfo
    from immich_memories.config import Config
    from immich_memories.generate import GenerationParams
    from immich_memories.processing.editorial_timing import (
        bind_editorial_timeline,
        timing_policy_for_params,
    )
    from immich_memories.processing.shot_layout import ShotLayout

    def photo(n: int) -> VideoClipInfo:
        taken = (FIRST + timedelta(days=n)).isoformat()
        stamps = dict.fromkeys(("fileCreatedAt", "fileModifiedAt", "updatedAt"), taken)
        asset = Asset(id=SHOTS[n], type="IMAGE", originalFileName="photo.jpg", **stamps)
        return VideoClipInfo(asset=asset, duration_seconds=4, width=1920, height=1080)

    config = Config()
    config.immich.url = "http://immich.invalid"
    config.immich.api_key = "test-scoped-key"
    config.title_screens.enabled = False
    config.effects.level = "auto"
    if worker:
        config.render.worker_base_url = "http://render.invalid"
        remember_abilities(config.render, NEW)
    attempt = tmp_path / "attempt"
    attempt.mkdir(parents=True)
    params = GenerationParams(
        clips=[photo(n) for n in range(COUNT)],
        output_path=tmp_path / "film.mp4",
        config=config,
        target_duration_seconds=49,
        clip_segments=dict.fromkeys(SHOTS, (0, 4)),
        editorial_selections=tuple(EditorialSelection(key, 0, 4, "still", None) for key in SHOTS),
        shot_layout=ShotLayout((1920, 1080)),
        memory_key_override="a-film",
        editorial_attempt_dir=attempt,
        scale_mode="blur",
    )
    policy = timing_policy_for_params(params)
    timeline = policy.resolve(
        [{"asset_id": key, "seconds": 4} for key in SHOTS],
        {clip.asset.id: clip.asset for clip in params.clips},
    )
    params.editorial_render_timing = bind_editorial_timeline(policy, timeline, SHOTS)
    params.timeline_plan = timeline
    if units:
        plan = DynamicPlan(units, 7, 0.6, passages=passages)
        (attempt / DYNAMIC_PLAN_FILE).write_text(json.dumps(plan_record(plan)))
    return params


@pytest.fixture(autouse=True)
def extras_are_vetted(monkeypatch):
    # WHY: the film's search and the store have tests of their own; here they let everything through.
    from immich_memories import generate_extra_pictures

    monkeypatch.setattr(
        generate_extra_pictures, "pictures_let_through", lambda _params, ids: frozenset(ids)
    )


def sent(params, health=NEW):
    """The request as the worker reads it off the wire, and as the app wrote it."""
    import httpx
    from immich_memories_render_worker.admission import certify_envelope
    from immich_memories_render_worker.models import RenderRequest

    body = build_render_request(params, remember_abilities(params.config.render, health))
    wire = httpx.Request("POST", "http://render.invalid/jobs", json=body)
    request = RenderRequest.model_validate_json(wire.content)
    certify_envelope(request)
    return request, body


class Stills:
    """Draws a photo beside a group again at its new length, for which there is no file here."""

    def can(self, clip):
        return clip.is_photo

    def __call__(self, clip):
        return clip


def draw_film(params, directory):
    """The film's clips once its effects are drawn, and what became of them."""
    planned, cut = planned_cut(params)
    clips = planned_clips(planned, cut["plan"]["clips"], directory)
    settings = AssemblySettings(encoding_plan=standalone_assembly_encoding_plan(28))
    made, _ = generate_dynamic.with_dynamic_units(params, clips, settings, directory, Stills())
    return SimpleNamespace(
        assembly_clips=tuple(made), drawn_effects=settings.drawn_effects, shots=tuple(clips)
    )


def by_worker(params, tmp_path):
    """The film a worker makes of it, its report as the app reads it, and the request."""
    from immich_memories_render_worker.film_effects import effects_report
    from immich_memories_render_worker.native_plan import generation_params

    request, body = sent(params)
    assets = {clip.asset.id: clip.asset for clip in params.clips}
    # WHY: the round trip needs the shots' metadata, not a running Immich server.
    client = SimpleNamespace(get_asset=lambda asset_id: assets[asset_id])
    received = generation_params(request, tmp_path / "worker", client, lambda *_: None)
    result = draw_film(received, tmp_path / "worker")
    report = json.loads(json.dumps(effects_report(request, result)))
    return result, report, body


def rows(clips):
    return [(clip.asset_id, pytest.approx(clip.duration, abs=0.01)) for clip in clips]


FILMS = {
    "a wall": lambda: (wall(6, 7, 8),),
    "a run nobody named": lambda: (faces(9),),
    "a join": lambda: (Unit("join", (Picture(SHOTS[2]), Picture(SHOTS[3])), "punch"), wall(6, 7)),
    "a map": lambda: (route(DAYS[0]), wall(6, 7, 8)),
}


@pytest.mark.parametrize("which", FILMS)
def test_a_worker_makes_the_film_the_app_makes(tmp_path, monkeypatch, drawn, which):
    routed(monkeypatch)
    here = draw_film(film(tmp_path / "here", *FILMS[which](), worker=False), tmp_path / "a")
    params = film(tmp_path / "there", *FILMS[which]())

    result, report, body = by_worker(params, tmp_path)

    assert here.drawn_effects.plan.units
    assert rows(result.assembly_clips) == rows(here.assembly_clips)
    # The app expects that film, from the report and the shots alone.
    expected = film_as_drawn(params, body, {"effects": report}, result.shots, tmp_path)
    assert rows(expected.clips) == rows(here.assembly_clips)
    assert [clip.extra for clip in expected.clips] == [clip.extra for clip in here.assembly_clips]
    assert expected.left_out == ()


def test_themed_shots_stand_together_on_both_sides(tmp_path, drawn):
    stand = (Passage((SHOTS[2], SHOTS[6], SHOTS[7], SHOTS[8]), "x"),)
    params = film(tmp_path / "there", wall(6, 7, 8), passages=stand)

    result, report, body = by_worker(params, tmp_path)
    expected = film_as_drawn(params, body, {"effects": report}, result.shots, tmp_path)

    order = [clip.asset_id for clip in expected.clips]
    assert order == [clip.asset_id for clip in result.assembly_clips]
    assert order.index(SHOTS[2]) + 1 == order.index(SHOTS[6])
    # Its date is of the shot it now stands beside, so no card opens for it.
    moved = expected.clips[order.index(SHOTS[2])]
    assert moved.date == expected.clips[order.index(SHOTS[6])].date


def test_an_effect_the_worker_could_not_draw_is_said_and_the_rest_stands(tmp_path, drawn):
    params = film(tmp_path / "there", wall(2, 3), wall(8, 9))
    drawn.breaks.add(SHOTS[2])

    result, report, body = by_worker(params, tmp_path)
    expected = film_as_drawn(params, body, {"effects": report}, result.shots, tmp_path)

    assert rows(expected.clips) == rows(result.assembly_clips)
    assert SHOTS[3] in [clip.asset_id for clip in expected.clips]
    assert SHOTS[9] not in [clip.asset_id for clip in expected.clips]
    assert len(expected.left_out) == 1
    assert "wall" in expected.left_out[0]


@pytest.mark.parametrize("lost", ["an effect", "a picture"])
def test_photos_that_take_over_lost_time_are_expected_so(tmp_path, monkeypatch, drawn, lost):
    """The photos around a loss play longer, up to the length the film was planned to have."""
    # The film pays for its groups before its photos do. Beside a wall of two photos the run's loss
    # changes nothing for them: that wall alone takes all the film may run longer.
    beside = (2, 3) if lost == "an effect" else (2, 3, 4, 5)
    params = film(tmp_path / "there", wall(*beside), faces(9))
    if lost == "an effect":
        drawn.breaks.add(SHOTS[2])
    else:
        # WHY: Immich no longer has this one, which only the worker finds out.
        monkeypatch.setattr(
            generate_dynamic,
            "picture_files",
            lambda params, ids, _directory: _files(
                params, [key for key in ids if key != EXTRAS[0]]
            ),
        )

    result, report, body = by_worker(params, tmp_path)
    expected = film_as_drawn(params, body, {"effects": report}, result.shots, tmp_path)

    assert rows(expected.clips) == rows(result.assembly_clips)
    # Told nothing of that length, the app expects a shorter film.
    with pytest.raises(ValueError, match="render worker"):
        film_as_drawn(params, body, {"effects": report | {"lasts": None}}, result.shots, tmp_path)


@pytest.mark.parametrize("change", ["order", "missing", "longer", "nothing said"])
def test_a_film_that_is_not_the_planned_one_is_refused(tmp_path, drawn, change):
    params = film(tmp_path / "there", wall(6, 7, 8))
    result, report, body = by_worker(params, tmp_path)
    played = report["film"]
    if change == "order":
        played[0], played[1] = played[1], played[0]
    elif change == "missing":
        del played[3]
    elif change == "longer":
        played[3][1] += 0.1
    status = {} if change == "nothing said" else {"effects": report}

    with pytest.raises(ValueError, match="render worker"):
        film_as_drawn(params, body, status, result.shots, tmp_path)


# --- the way a family went ------------------------------------------------------------------


def routed(monkeypatch):
    """Two recorded days beside the cut; the track of each starts at the door."""

    def recorded(n, day):
        start = datetime(day.year, day.month, day.day, 9, tzinfo=UTC).timestamp()
        fixes = ((start + 60 * m, HOME + n + 0.001 * m, 4.0, None) for m in range(20))
        line = Line.of(fixes)
        piece = RoutePiece(day, line, TrackPart(f"private-{n}.gpx", 0.0, line.start, line.end))
        return RouteDay(
            day=day,
            pieces=(piece,),
            sport=SportFamily.RIDE,
            metres=2000.0,
            climb=None,
            length_by=Source.DOUBTFUL,
            timer=None,
        )

    routes = FilmRoutes(days=tuple(recorded(n, day) for n, day in enumerate(DAYS)))
    from immich_memories import generate_film_effects

    # WHY: reading track files has tests of its own; this is about what leaves the app.
    monkeypatch.setattr(generate_film_effects, "routes_of", lambda _params: routes)
    return routes


def test_only_the_line_of_a_day_with_a_map_is_sent(tmp_path, monkeypatch, drawn):
    params = film(tmp_path, route(DAYS[1]), wall(6, 7, 8))
    routes = routed(monkeypatch)

    request, body = sent(params)

    assert body["effects"]["plan"]["units"][0]["effect"] == ROUTE_ABOVE
    [day] = body["effects"]["routes"]["days"]
    assert day["day"] == DAYS[1].isoformat()
    assert "private-" not in json.dumps(body["effects"]["routes"])
    from immich_memories_render_worker.film_effects import film_effects

    [came] = film_effects(request).routes.days
    [line], [kept] = [p.line for p in came.pieces], [p.line for p in routes.days[1].pieces]
    assert line.latitudes.tolist() == kept.latitudes.tolist()
    assert line.times.tolist() == kept.times.tolist()


def test_a_film_without_a_map_sends_no_route(tmp_path, monkeypatch, drawn):
    params = film(tmp_path, wall(6, 7, 8))
    routed(monkeypatch)

    assert sent(params)[1]["effects"]["routes"] is None


def test_in_privacy_mode_there_is_no_map_and_no_route(tmp_path, monkeypatch, drawn, caplog):
    params = film(tmp_path, route(DAYS[1]), wall(6, 7, 8))
    routed(monkeypatch)
    params.privacy_mode = True

    with caplog.at_level(logging.INFO):
        _, body = sent(params)

    assert body["effects"]["routes"] is None
    assert [unit["effect"] for unit in body["effects"]["plan"]["units"]] == ["wall"]
    assert "no route is sent" in caplog.text


def test_no_position_is_in_a_repr_a_log_or_an_error(tmp_path, monkeypatch, drawn, caplog):
    params = film(tmp_path, route(DAYS[1]), wall(6, 7, 8))
    routed(monkeypatch)
    with caplog.at_level(logging.DEBUG):
        request, body = sent(params)
    from immich_memories_render_worker.film_effects import film_effects
    from immich_memories_render_worker.models import RenderRequest

    where = str(HOME + 1)[:7]
    assert where in json.dumps(body)
    assert where not in repr(request) + str(request) + repr(film_effects(request)) + caplog.text
    body["effects"]["routes"]["days"][0]["pieces"][0]["times"].pop()
    damaged = RenderRequest.model_validate(body)
    with pytest.raises(ValueError, match="routes can't be read") as error:
        film_effects(damaged)
    assert where not in repr(error.value)
    assert error.value.__cause__ is None
    assert error.value.__suppress_context__


@pytest.mark.parametrize("fails", [False, True])
def test_a_worker_keeps_no_route_once_the_job_is_over(tmp_path, monkeypatch, drawn, caplog, fails):
    from time import monotonic, sleep

    from fastapi.testclient import TestClient

    from conftest import stub_artifact

    params = film(tmp_path / "app", route(DAYS[1]), wall(6, 7, 8))
    routed(monkeypatch)
    _, body = sent(params)
    where = str(HOME + 1)[:7]

    class Renderer:
        def health(self):
            return {"ready": True}

        def render(self, _request, directory, _progress):
            (directory / "map.txt").write_text(where)
            if fails:
                raise RuntimeError("no such font")
            return stub_artifact(directory)

    folder = tmp_path / "worker"
    headers = {"Authorization": f"Bearer {WORKER_TOKEN}"}
    # WHY: only what the job leaves behind is tested, not the drawing.
    with (
        caplog.at_level(logging.DEBUG),
        TestClient(worker_app(folder, Renderer()), base_url="http://localhost") as http,
    ):
        job = http.post("/jobs", json=body, headers=headers).json()
        until = monotonic() + 20
        while (status := http.get(f"/jobs/{job['job_id']}", headers=headers)).json()["state"] in {
            "queued",
            "running",
        }:
            assert monotonic() < until
            sleep(0.05)
        assert where not in status.text
        http.delete(f"/jobs/{job['job_id']}", headers=headers)
    left = [path for path in folder.rglob("*") if path.is_file()]
    assert not [path for path in left if where.encode() in path.read_bytes()]
    assert where not in caplog.text


# --- what cannot be read, and who cannot draw -------------------------------------------------


@pytest.mark.parametrize(
    "damage",
    [
        lambda part: part["plan"].update(seed=8),
        lambda part: part.update(heads={SHOTS[0]: {"where": HOME}}),
        lambda part: part.update(routes={"role": "centre", "days": [{"secret": HOME}]}),
    ],
)
def test_effects_that_cannot_be_read_are_refused_without_their_words(tmp_path, drawn, damage):
    from immich_memories_render_worker.admission import EnvelopeDrift, certify_envelope
    from immich_memories_render_worker.models import RenderRequest

    _, body = sent(film(tmp_path, wall(6, 7, 8)))
    damage(body["effects"])

    with pytest.raises(EnvelopeDrift) as error:
        certify_envelope(RenderRequest.model_validate(body))

    assert str(HOME) not in str(error.value)


@pytest.mark.parametrize("contract", [3, 4])
def test_a_worker_from_before_effects_is_sent_what_it_knows(tmp_path, drawn, contract):
    params = film(tmp_path, wall(6, 7, 8), route(DAYS[0]))

    _, body = sent(params, {"contract_version": contract})

    assert "effects" not in body
    assert "map_seconds" not in body["memory"]
    assert "overpass_url" not in body["network"]
    assert ("song_cues" in body["plan"]) is (contract == 4)
    assert all(("sound_off" in clip) is (contract == 4) for clip in body["plan"]["clips"])


def test_a_silenced_clip_needs_a_worker_that_knows_the_word(tmp_path, drawn):
    params = film(tmp_path)
    chosen = params.editorial_selections
    params.editorial_selections = (*chosen[:2], replace(chosen[2], sound_off=True), *chosen[3:])

    with pytest.raises(ValueError, match="update the render worker"):
        sent(params, {"contract_version": 3})


def test_an_unknown_word_in_the_effects_is_refused(tmp_path, drawn):
    from immich_memories_render_worker.models import RenderRequest

    _, body = sent(film(tmp_path, wall(6, 7, 8)))
    body["effects"]["later"] = 1

    with pytest.raises(ValidationError):
        RenderRequest.model_validate(body)


# --- what the drawing asks besides the plan ----------------------------------------------------


def test_what_the_app_saw_on_a_photo_is_not_looked_for_again(tmp_path, drawn, monkeypatch):
    from immich_memories_render_worker.native_plan import generation_params

    from immich_memories.analysis.facts.framing_target import Surroundings
    from immich_memories.generate_heads import FilmHeads
    from immich_memories.photos.found_heads import Head, Seen

    seen = Seen((Head((0.1, 0.2, 0.3, 0.5), 0.05),), None, Surroundings((0.0, 1.0), (0.2, 0.9)))
    looked = []

    def look(_self, asset, _params, _frame):
        looked.append(asset.id)
        return None if asset.id == SHOTS[1] else seen

    params = film(tmp_path, wall(6, 7, 8))
    params.scale_mode = "faces"
    with monkeypatch.context() as here:
        # WHY: finding heads needs a model file; what it found is this test's input.
        here.setattr(FilmHeads, "_found", look)
        request, _body = sent(params)
    assert sorted(looked) == sorted(SHOTS)

    assets = {clip.asset.id: clip.asset for clip in params.clips}
    client = SimpleNamespace(
        get_asset=lambda asset_id: assets[asset_id], get_asset_faces=lambda _asset_id: []
    )
    there = generation_params(request, tmp_path / "worker", client, lambda *_: None)
    # No finder is installed here: what comes back is what the app said.
    assert there.heads.seen_on(assets[SHOTS[0]], there) == seen
    assert there.heads.seen_on(assets[SHOTS[1]], there) is None
    assert there.scale_mode == "faces"


def test_a_worker_that_draws_no_effects_is_not_sent_the_look_it_does_not_know(tmp_path, drawn):
    params = film(tmp_path)
    params.scale_mode = "faces"

    request, _body = sent(params, {"contract_version": 3})

    assert request.effects is None
    assert request.options.scale_mode == "crop"


def test_the_live_photos_that_may_stand_still_are_sent(tmp_path, drawn, monkeypatch):
    from immich_memories import generate_film_effects

    # WHY: which Live Photos are quiet is read from the store, which has tests of its own.
    monkeypatch.setattr(
        generate_film_effects, "standing_photos", lambda _params: frozenset({SHOTS[7], "another"})
    )

    request, _body = sent(film(tmp_path, wall(6, 7, 8)))

    assert list(map(str, request.effects.standing)) == [SHOTS[7]]


def test_a_group_has_the_caption_of_the_film_with_its_effects(tmp_path, drawn, monkeypatch):
    from immich_memories_render_worker.native_plan import generation_params

    from immich_memories import generate_film_places
    from immich_memories.generate_film_places import FilmPlaces, ShotPlace

    def named(_params, cut, _slots):
        rows = [row["asset_id"] for row in cut["plan"]["clips"]]
        # A town is named where it first comes up: on the group, once there is one.
        first = next((key for key in rows if key not in SHOTS), SHOTS[10])
        return FilmPlaces(
            {key: ShotPlace("Town", "Town" if key == first else None) for key in rows}
        )

    # WHY: naming places asks a geocoder; which rows it is asked about is this test's subject.
    monkeypatch.setattr(generate_film_places, "resolve_film_places", named)
    params = film(tmp_path, faces(9))
    params.add_place_overlay = True
    [run] = [unit.key for unit in params_plan(params).units]

    request, _body = sent(params)

    assets = {clip.asset.id: clip.asset for clip in params.clips}
    client = SimpleNamespace(get_asset=lambda asset_id: assets[asset_id])
    there = generation_params(request, tmp_path / "worker", client, lambda *_: None)
    assert there.film_places.caption_of(run) == "Town"
    assert there.film_places.caption_of(SHOTS[10]) is None


def params_plan(params):
    from immich_memories.generate_film_effects import plan_of

    return plan_of(params)


def test_a_plan_that_cannot_be_read_costs_the_effects_and_not_the_film(tmp_path, drawn, caplog):
    params = film(tmp_path, wall(6, 7, 8))
    (params.editorial_attempt_dir / DYNAMIC_PLAN_FILE).write_text("[1")

    with caplog.at_level(logging.WARNING):
        request, _body = sent(params)

    assert request.effects is None
    assert len(request.plan.clips) == COUNT


def test_routes_that_cannot_be_read_cost_the_map_and_say_no_place(
    tmp_path, monkeypatch, drawn, caplog
):
    from immich_memories import generate_film_effects

    def broken(_params):
        raise ValueError("no point at 12.345678")

    monkeypatch.setattr(generate_film_effects, "routes_of", broken)

    with caplog.at_level(logging.DEBUG):
        request, _body = sent(film(tmp_path, route(DAYS[0])))

    assert request.effects.routes is None
    assert "The film's routes could not be sent: ValueError" in caplog.text
    assert "12.345678" not in caplog.text


# --- through the worker's API -----------------------------------------------------------------


class Worker:
    """A worker that lays the film out as the real one does; its picture is a plain colour."""

    def __init__(self, params, tmp_path, effects=NEW["effects"]):
        self.assets = {clip.asset.id: clip.asset for clip in params.clips}
        self.folder, self.effects, self.seen = tmp_path / "drawn", effects, []

    def health(self):
        said = {"effects": self.effects, "effects_machine": "cpu"} if self.effects else {}
        return {"ready": True} | said

    def render(self, request, directory, _progress):
        from immich_memories_render_worker.film_effects import effects_report
        from immich_memories_render_worker.native_plan import generation_params

        from conftest import stub_artifact

        self.seen.append(request)
        client = SimpleNamespace(get_asset=lambda asset_id: self.assets[asset_id])
        result = draw_film(generation_params(request, self.folder, client, None), self.folder)
        seconds = sum(clip.duration for clip in result.assembly_clips)
        joins = 0.5 * (len(result.assembly_clips) - 1)
        shots = [
            {"asset_id": clip.asset_id, "duration": clip.duration, "is_photo": True}
            for clip in result.shots
        ]
        return stub_artifact(
            directory,
            size="1920x1080",
            seconds=round(seconds - joins, 2),
            clips=tuple(shots),
            effects=effects_report(request, result),
        )


def render_with(params, tmp_path, worker):
    from fastapi.testclient import TestClient

    from immich_memories.processing.remote_render import RemoteRenderClient

    params.config.render.worker_token = WORKER_TOKEN
    app = worker_app(tmp_path / "worker", worker)
    with TestClient(app, base_url="http://localhost") as http:
        client = RemoteRenderClient(params.config.render, client=http)
        return client.render(params, tmp_path / "received.mp4", lambda *_: None)


def test_the_app_gets_the_film_with_its_effects_from_the_worker(tmp_path, drawn, caplog):
    params = film(tmp_path, wall(2, 3, 4), wall(8, 9))
    drawn.breaks.add(SHOTS[8])
    worker = Worker(params, tmp_path)

    with caplog.at_level(logging.WARNING):
        received = render_with(params, tmp_path, worker)

    played = [clip.asset_id for clip in received.assembly_clips]
    # The first wall is one clip for its three shots; the other gave way to its own.
    assert played == [key for key in SHOTS if key not in SHOTS[3:5]]
    assert received.clips_selected == COUNT
    assert "Render worker: The film's wall effect is left out" in caplog.text


def test_a_worker_without_effects_makes_the_plain_film_and_the_log_says_so(tmp_path, drawn, caplog):
    params = film(tmp_path, wall(2, 3, 4))
    worker = Worker(params, tmp_path, effects=None)

    with every_warning_said_again(), caplog.at_level(logging.WARNING):
        received = render_with(params, tmp_path, worker)

    assert [clip.asset_id for clip in received.assembly_clips] == SHOTS
    assert worker.seen[0].effects is None
    said = [row.message for row in caplog.records if "draws no effects" in row.message]
    assert len(said) == 1
