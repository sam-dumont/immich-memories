"""A shaped Flash take: score, rearrange, then the song; anything wrong leaves Flash's own."""

from __future__ import annotations

import json

import pytest

from immich_memories.audio.abc_score import parse_score
from immich_memories.audio.generators.base import GenerationFailure, GenerationTimeout
from immich_memories.audio.generators.flash_backend import keep_score
from immich_memories.audio.generators.flash_shape import make_take
from immich_memories.audio.score_shape import FilmShape
from tests.test_score_shape import _score

_SHAPE = FilmShape(film_seconds=89.0, moment_seconds=48.0)
_PAYLOAD = {"duration": 97.0, "seed": 1, "bpm_band": [100, 125]}


class _Flash:
    def __init__(self, score: str, fail=lambda _payload: False):
        self.score, self.fail, self.asked = score, fail, []

    async def __call__(self, payload: dict) -> dict:
        self.asked.append(payload)
        if self.fail(payload):
            raise GenerationFailure("worker", reason="out of memory")
        abc = payload.get("score", self.score)
        return {"abc": abc, "bpm": 120, "planned_bpm": float(payload.get("bpm", 133))}


async def test_the_song_is_made_from_the_shaped_score_at_the_scores_tempo():
    flash = _Flash(_score())

    data = await make_take(flash, _PAYLOAD, _SHAPE)

    score_pass, song = flash.asked
    assert score_pass["score_only"] is True
    assert song["bpm"] == 120 and len(parse_score(song["score"]).metres) == 45
    assert data["abc"] == song["score"] and data["own_abc"] == _score()
    assert data["planned_bpm"] == 133 and data["shape"]["reason"] == ""
    # 45 bars fill the 89 s film; its last bar before the outro.
    outro = dict(data["shape"]["plan"])["outro"]
    assert data["shape"]["ending_from"] == round(89 * (44 - outro) / 45, 2) < 89


async def test_a_score_that_cannot_be_shaped_is_played_as_flash_wrote_it():
    flash = _Flash(_score((("verse", 4),)))

    data = await make_take(flash, _PAYLOAD, _SHAPE)

    assert flash.asked[1]["score"] == flash.score
    assert data["shape"]["reason"] and data["shape"]["ending_from"] is None


async def test_a_failed_score_pass_still_gives_the_film_its_song():
    flash = _Flash(_score(), fail=lambda payload: "score_only" in payload)

    data = await make_take(flash, _PAYLOAD, _SHAPE)

    assert flash.asked[-1] == _PAYLOAD
    assert data["shape"]["reason"]


async def test_a_failed_song_from_the_shaped_score_falls_back_to_flashs_own():
    own = _score()
    flash = _Flash(own, fail=lambda p: p.get("score") not in (None, own))

    data = await make_take(flash, _PAYLOAD, _SHAPE)

    assert flash.asked[-1]["score"] == own and data["abc"] == own
    assert data["shape"]["reason"]


@pytest.mark.parametrize("hangs", ["score_only", "score"])
async def test_a_flash_that_times_out_is_not_started_again(hangs, caplog):
    asked = []

    async def run(payload: dict) -> dict:
        asked.append(payload)
        if hangs in payload:
            raise GenerationTimeout("worker", reason="timed out")
        return {"abc": _score(), "bpm": 120, "planned_bpm": 120.0}

    with pytest.raises(GenerationTimeout):
        await make_take(run, _PAYLOAD, _SHAPE)

    assert hangs in asked[-1] and len(asked) == (1 if hangs == "score_only" else 2)
    assert "not tried again" in caplog.text


async def test_a_film_with_no_shape_or_a_take_shorter_than_it_is_one_plain_take():
    for payload, shape in ((_PAYLOAD, None), ({"duration": 60.0}, _SHAPE)):
        flash = _Flash(_score())

        await make_take(flash, payload, shape)

        assert flash.asked == [payload]


async def test_both_scores_and_the_plan_are_kept_beside_the_take(tmp_path):
    data = await make_take(_Flash(_score()), _PAYLOAD, _SHAPE)

    kept = keep_score(data, tmp_path / "flash_v0.wav")

    assert kept.read_text() == data["abc"]
    assert (tmp_path / "flash_v0.own.abc").read_text() == _score()
    plan = json.loads((tmp_path / "flash_v0.shape.json").read_text())
    assert sum(bars for _, bars in plan["plan"]) == 45


async def test_the_plan_records_chapters_even_without_a_biggest_moment(tmp_path):
    shape = FilmShape(89.0, None, chapter_seconds=(40.0,), video_stretches=((52.0, 64.0),))

    data = await make_take(_Flash(_score()), _PAYLOAD, shape)
    keep_score(data, tmp_path / "flash_v0.wav")

    record = json.loads((tmp_path / "flash_v0.shape.json").read_text())
    assert record["moment_seconds"] is None
    assert record["chapter_seconds"] == [40.0]
    assert record["video_stretches"] == [[52.0, 64.0]]


async def test_flash_is_given_the_tempo_its_score_is_written_in():
    """Another tempo beside the same score makes Flash play another song."""
    # It says it kept 120 and writes 118.
    flash = _Flash(_score().replace("Q:1/4=120", "Q:1/4=118"))

    await make_take(flash, _PAYLOAD, _SHAPE)

    assert "Q:1/4=118" in flash.asked[-1]["score"] and flash.asked[-1]["bpm"] == 118


@pytest.mark.parametrize(
    ("score", "fail", "why"),
    [
        ("", lambda _: False, "Flash wrote no score to shape"),
        (_score(), lambda asked: "score" in asked, "Flash could not play the shaped score"),
        (_score(extra="w:la la\n"), lambda _: False, "lyrics"),
    ],
)
async def test_a_song_that_is_not_shaped_says_why_in_one_line(score, fail, why, caplog):
    data = await make_take(_Flash(score, fail), _PAYLOAD, _SHAPE)

    lines = [each.getMessage() for each in caplog.records if "not shaped" in each.getMessage()]
    assert len(lines) == 1 and why in lines[0]
    assert why in data["shape"]["reason"]
