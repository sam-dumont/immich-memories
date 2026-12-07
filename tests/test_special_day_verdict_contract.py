"""A day verdict does not depend on unused display copy or truthy strings."""

import json
from unittest.mock import patch

import pytest

from immich_memories.analysis.special_days.detection import ask_if_special
from immich_memories.automation.special_day_scan import scan_year
from immich_memories.config.models.llm import LLMConfig
from tests.annotation_rows import annotation_store
from tests.test_special_day_captions import _a_real_day, _verdict_response


@pytest.mark.parametrize(
    "display",
    [
        {
            "title": {"unused": True},
            "subtitle": None,
            "what": "An ordinary afternoon. " * 20,
            "window": "unused",
        },
        {},
    ],
    ids=["irrelevant", "absent"],
)
def test_an_explicit_negative_is_banked_without_validating_unused_display_copy(tmp_path, display):
    assets, captions = _a_real_day(captioned=30)
    reply = _verdict_response(json.dumps({"special": False, **display}))
    config = LLMConfig(
        enabled=True, base_url="http://localhost:11434", model="day-reader", provider="ollama"
    )
    # WHY: the provider is external; the public reader and its bank stay real.
    with patch("httpx.AsyncClient.post", return_value=reply) as post:
        first = ask_if_special(assets, config, captions=captions, judgments=annotation_store())
        repeated = ask_if_special(assets, config, captions=captions, judgments=annotation_store())

    assert first.judged and not first.special
    assert first.title == first.subtitle == first.what == ""
    assert first.window is None
    assert repeated == first
    assert post.call_count == 1


@pytest.mark.parametrize("banked", [False, True])
@pytest.mark.parametrize("subtitle", [{"subtitle": None}, {}], ids=["null", "omitted"])
def test_a_positive_day_can_have_an_optional_subtitle(tmp_path, banked, subtitle):
    assets, captions = _a_real_day(captioned=30)
    reply = _verdict_response(
        json.dumps(
            {"special": True, "title": "A race", "what": "A race", "window": None, **subtitle}
        )
    )
    # WHY: only the provider response is simulated; title grounding and caching run normally.
    with patch("httpx.AsyncClient.post", return_value=reply) as post:
        verdict = ask_if_special(
            assets,
            LLMConfig(
                enabled=True,
                base_url="http://localhost:11434",
                model="day-reader",
                provider="ollama",
            ),
            captions=captions,
            judgments=annotation_store() if banked else None,
        )

    assert verdict.judged and verdict.special
    assert verdict.title == "A race"
    assert verdict.subtitle == ""
    assert post.call_count == 1


@pytest.mark.parametrize("route", ["facts", "captions", "banked"])
@pytest.mark.parametrize(
    "raw",
    [
        '{"special":"false","title":"A race","what":"A race"}',
        '{"special":1,"title":"A race","what":"A race"}',
        '{"special":null,"title":"A race","what":"A race"}',
        '{"special":false,"special":true,"title":"A race","what":"A race"}',
        '{"special":true,"title":null,"what":"A race"}',
        '{"special":true,"what":"A race"}',
        json.dumps({"special": True, "title": "A" * 91, "what": "A race"}),
        '{"special":true,"title":"A race","subtitle":[],"what":"A race"}',
        '{"special":true,"title":"A race","what":"A race","extra":true}',
        '{"special":true,"title":"A race"',
    ],
)
def test_an_invalid_day_answer_stays_unjudged_on_every_route(tmp_path, route, raw):
    assets, captions = _a_real_day(captioned=30)
    if route == "facts":
        captions = {}
        for asset in assets:
            asset.llm_description = "People cross a finish line."
    # WHY: these are malformed provider replies, with no real inference or network access.
    with patch("httpx.AsyncClient.post", return_value=_verdict_response(raw)):
        verdict = ask_if_special(
            assets,
            LLMConfig(
                enabled=True,
                base_url="http://localhost:11434",
                model="day-reader",
                provider="ollama",
            ),
            captions=captions,
            judgments=annotation_store() if route == "banked" else None,
        )

    assert not verdict.judged and not verdict.special


@pytest.mark.parametrize("route", ["facts", "captions", "banked"])
def test_a_description_longer_than_asked_is_cut_not_a_reason_to_drop_the_day(tmp_path, route):
    """A race day (09-28): the small reader said yes, titled it, and described it in 170
    characters where 80 were asked for. The day was left unjudged three times in three. The
    verdict and the title are the answer; the description is cut at a word."""
    assets, captions = _a_real_day(captioned=30)
    if route == "facts":
        captions = {}
        for asset in assets:
            asset.llm_description = "People cross a finish line."
    long = "A race track with a red car, a green car, a blue car and spectators along the fence all morning"
    raw = json.dumps({"special": True, "title": "A race", "subtitle": long, "what": long})
    # WHY: the provider's reply is the only external boundary.
    with patch("httpx.AsyncClient.post", return_value=_verdict_response(raw)):
        verdict = ask_if_special(
            assets,
            LLMConfig(
                enabled=True,
                base_url="http://localhost:11434",
                model="day-reader",
                provider="ollama",
            ),
            captions=captions,
            judgments=annotation_store() if route == "banked" else None,
        )

    assert verdict.judged and verdict.special and verdict.title == "A race"
    assert len(verdict.what) <= 80 and long.startswith(verdict.what)
    assert not verdict.what.endswith(" ")


def test_a_negative_day_verdict_no_longer_vetoes_the_months_proposed_occasion(tmp_path):
    """The day question called a house move and trip days abroad ordinary (#2667): its verdict
    names the day, and the code's rule decides whether it is kept."""
    assets, captions = _a_real_day(captioned=30)
    config = LLMConfig(
        enabled=True, base_url="http://localhost:11434", model="day-reader", provider="ollama"
    )
    # WHY: simulate the external model's month proposal, its day rejection and the title.
    replies = [
        _verdict_response('{"occasions":[{"run":"R1","what":"A race"}]}'),
        _verdict_response('{"special":false}'),
        _verdict_response('{"title":"A race"}'),
    ]
    with patch("httpx.AsyncClient.post", side_effect=replies) as post:
        found = scan_year(
            assets,
            llm_config=config,
            home=None,
            captions=captions,
            judgments=annotation_store(),
        )

    assert [entry.title for entry in found] == ["A race"]
    assert post.call_count == 3
