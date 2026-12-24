"""A shaped Flash take: score, rearrange, then the song; anything wrong leaves Flash's own."""

from __future__ import annotations

import json

from immich_memories.audio.abc_score import parse_score
from immich_memories.audio.generators.base import GenerationFailure
from immich_memories.audio.generators.flash_backend import keep_score
from immich_memories.audio.generators.flash_shape import make_take
from immich_memories.audio.score_shape import FilmShape
from tests.test_score_shape import _score

_SHAPE = FilmShape(film_seconds=89.0, moment_seconds=48.0)
_PAYLOAD = {"duration": 97.0, "seed": 1}


class _Flash:
    def __init__(self, score: str, fail=lambda _payload: False):
        self.score, self.fail, self.asked = score, fail, []

    def __call__(self, payload: dict) -> dict:
        self.asked.append(payload)
        if self.fail(payload):
            raise GenerationFailure("worker", reason="out of memory")
        abc = payload.get("score", self.score)
        return {"abc": abc, "bpm": 120, "planned_bpm": float(payload.get("bpm", 133))}


def test_the_song_is_made_from_the_shaped_score_at_the_scores_tempo():
    flash = _Flash(_score())

    data = make_take(flash, _PAYLOAD, _SHAPE)

    score_pass, song = flash.asked
    assert score_pass["score_only"] is True
    assert song["bpm"] == 120 and len(parse_score(song["score"]).metres) == 45
    assert data["abc"] == song["score"] and data["own_abc"] == _score()
    assert data["planned_bpm"] == 133 and data["shape"]["reason"] == ""


def test_a_score_that_cannot_be_shaped_is_played_as_flash_wrote_it():
    flash = _Flash(_score((("verse", 4),)))

    data = make_take(flash, _PAYLOAD, _SHAPE)

    assert flash.asked[1]["score"] == flash.score
    assert data["shape"]["reason"]


def test_a_failed_score_pass_still_gives_the_film_its_song():
    flash = _Flash(_score(), fail=lambda payload: "score_only" in payload)

    data = make_take(flash, _PAYLOAD, _SHAPE)

    assert flash.asked[-1] == _PAYLOAD
    assert data["shape"]["reason"]


def test_a_failed_song_from_the_shaped_score_falls_back_to_flashs_own():
    own = _score()
    flash = _Flash(own, fail=lambda p: p.get("score") not in (None, own))

    data = make_take(flash, _PAYLOAD, _SHAPE)

    assert flash.asked[-1]["score"] == own and data["abc"] == own
    assert data["shape"]["reason"]


def test_a_film_with_no_shape_or_a_take_shorter_than_it_is_one_plain_take():
    for payload, shape in ((_PAYLOAD, None), ({"duration": 60.0}, _SHAPE)):
        flash = _Flash(_score())

        make_take(flash, payload, shape)

        assert flash.asked == [payload]


def test_both_scores_and_the_plan_are_kept_beside_the_take(tmp_path):
    data = make_take(_Flash(_score()), _PAYLOAD, _SHAPE)

    kept = keep_score(data, tmp_path / "flash_v0.wav")

    assert kept.read_text() == data["abc"]
    assert (tmp_path / "flash_v0.own.abc").read_text() == _score()
    plan = json.loads((tmp_path / "flash_v0.shape.json").read_text())
    assert sum(bars for _, bars in plan["plan"]) == 45
