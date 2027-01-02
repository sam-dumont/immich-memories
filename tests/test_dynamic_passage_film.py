"""A passage in the film it was planned for: in its place, cut into and out of, and paid for."""

from __future__ import annotations

from dataclasses import replace

import pytest

from immich_memories import generate_dynamic
from immich_memories.analysis.dynamic import step
from immich_memories.analysis.dynamic.saved import read_dynamic_plan
from immich_memories.processing.editorial_timing import bind_editorial_timeline
from immich_memories.processing.film_timeline import shots_shown
from immich_memories.processing.timeline_preview import film_sequence
from tests.test_dynamic_film import (  # noqa: F401 -- the fixtures among them
    ALL,
    COUNT,
    Drawer,
    Stills,
    _cards,
    _made,
    _music_request,
    _only_holds_longer,
    _planned,
    _settings,
    _shots,
    _shown,
    cut,
    drawn_files_play,
)
from tests.test_dynamic_passage import passage
from tests.test_dynamic_plan import Maker
from tests.test_editorial_owner_edits import timing_policy_for_params

pytestmark = pytest.mark.usefixtures("effects_on")

ROOMY = 80


@pytest.fixture
def ride(monkeypatch):
    drawing = Drawer()
    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {"ride": drawing})
    return drawing


@pytest.fixture
def roomy(cut):  # noqa: F811
    """The saved cut of a film that was allowed far more than its fourteen photos fill."""
    params, _ = cut
    params = replace(params, target_duration_seconds=ROOMY)
    policy = timing_policy_for_params(params)
    timeline = policy.resolve(
        [{"asset_id": key, "seconds": 4} for key in ALL],
        {clip.asset.id: clip.asset for clip in params.clips},
    )
    params.editorial_render_timing = bind_editorial_timeline(policy, timeline, ALL)
    params.timeline_plan = timeline
    return params


def ride_from(before, after, least=8, comfortable=10):
    names = (None if n is None else f"chosen-{n}" for n in (before, after))
    return passage(*names, least, comfortable)


def test_a_passage_plays_between_its_shots_and_nobody_s_photo_pays(roomy, ride):
    _planned(roomy, Maker(ride_from(4, 5, 4, 4), ride_from(9, 10, 4, 4)), allowed=ROOMY)

    clips, made, extra = _shown(roomy)

    names = [clip.asset_id for clip in made]
    assert names[5] == "passage-chosen-4-chosen-5"
    assert names[11] == "passage-chosen-9-chosen-10"
    lengths = read_dynamic_plan(roomy.editorial_attempt_dir).lengths
    assert not {"chosen-4", "chosen-5", "chosen-9", "chosen-10"} & lengths.keys()
    expected = []
    for clip in clips:
        if clip.asset_id in {"chosen-4", "chosen-9"}:
            clip = replace(clip, outgoing_transition="cut")
        if clip.asset_id in lengths:
            clip = Stills()(replace(clip, duration=lengths[clip.asset_id]))
        expected.append(clip)
    assert [clip for clip in made if not clip.extra] == expected
    assert sum(c.duration for c in expected) == pytest.approx(sum(c.duration for c in clips))
    assert [clip.outgoing_transition for clip in made if clip.extra] == ["cut", "cut"]
    assert (_shots(clip for clip in made if not clip.extra), shots_shown(made)) == (ALL, COUNT)
    # Two passages of 2.4 s, and the two fades between days that they end.
    faded = extra - 4.8
    assert faded == pytest.approx(2 * 2 * roomy.transition_duration)


def test_two_passages_of_one_length_are_drawn_apart(roomy, ride):
    _planned(roomy, Maker(ride_from(4, 5), ride_from(9, 10)), allowed=ROOMY)

    _shown(roomy)

    assert [asked.unit.beside[0] for asked in ride.asked] == ["chosen-4", "chosen-9"]


@pytest.mark.parametrize("beats", [(), (0.5, 1.0)])
def test_with_a_beat_to_come_the_plan_s_drawing_is_a_sketch(roomy, ride, beats, monkeypatch):
    _planned(roomy, Maker(ride_from(4, 5)), allowed=ROOMY)
    settings = _settings()
    settings.beat_times = beats
    monkeypatch.setattr("tests.test_dynamic_film._settings", lambda: settings)

    _shown(roomy)

    [asked] = ride.asked
    assert asked.sketch is bool(beats)


def test_a_passage_opens_the_film_after_its_title_and_one_goes_into_the_ending(roomy, ride):
    _planned(roomy, Maker(ride_from(None, 0), ride_from(13, None)), allowed=ROOMY)
    titles = _cards()

    _, made, _ = _shown(roomy, titles=titles)

    order = [clip.asset_id for clip in film_sequence(made, titles)]
    assert order[:3] == ["title_screen", "passage-film-chosen-0", "chosen-0"]
    assert order[-3:] == ["chosen-13", "passage-chosen-13-film", "ending_screen"]
    # How the film goes into its ending is the ending's own affair.
    assert (made[0].outgoing_transition, made[-1].outgoing_transition) == ("cut", None)


def test_a_passage_that_cannot_be_drawn_leaves_a_plain_film(roomy, monkeypatch, caplog):
    def fails(*_args):
        raise OSError("no route")

    monkeypatch.setattr(generate_dynamic, "_DRAWERS", {"ride": fails})
    _planned(roomy, Maker(ride_from(4, 5)), allowed=ROOMY)

    clips, made, extra = _shown(roomy)

    # Its shots by date, the photos with the time of the passage: the song still ends the film.
    _only_holds_longer(made, clips)
    assert extra > 0
    assert "The film's ride effect is left out" in caplog.text


def test_the_music_is_made_for_the_film_with_its_passages(roomy, tmp_path, monkeypatch, ride):
    without = _music_request(roomy, tmp_path, monkeypatch)
    _planned(roomy, Maker(ride_from(4, 5)), allowed=ROOMY)

    request = _music_request(roomy, tmp_path, monkeypatch)

    _, made, extra = _shown(roomy)
    assert request["video_duration"] - without["video_duration"] == pytest.approx(extra, rel=0.05)
    asked = [(c.asset_id, c.duration, c.outgoing_transition) for c in request["assembly_clips"]]
    assert asked == [
        (clip.asset_id, pytest.approx(clip.duration), clip.outgoing_transition) for clip in made
    ]


def test_a_maker_is_told_what_the_film_was_allowed_and_did_not_use(tmp_path, monkeypatch):
    maker = Maker()
    monkeypatch.setattr(step, "_MAKERS", (lambda _film: maker,))

    attempt = _made(tmp_path)

    [seen] = maker.cuts
    assert 0 < seen.allowed_seconds < 60
    assert seen.unused_seconds < 0.1 * seen.allowed_seconds
    assert read_dynamic_plan(attempt).units == ()
