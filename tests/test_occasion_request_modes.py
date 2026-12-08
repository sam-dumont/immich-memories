"""Occasion decisions request the JSON mode their parsers require."""

import json

import httpx
import pytest

from immich_memories.analysis.special_days.event_title import EventTitle
from immich_memories.config.models.llm import LLMConfig
from immich_memories.conformance.fixtures import race_assets
from tests.annotation_rows import annotation_store


def _model_reply(monkeypatch, answer):
    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]
            },
        )

    transport = httpx.MockTransport(respond)
    # WHY: only the external HTTP provider is replaced; the real producer and store run.
    monkeypatch.setattr(httpx.AsyncClient, "_transport_for_url", lambda *_: transport)
    return (
        LLMConfig(enabled=True, model="fixture", base_url="https://reader.example/v1"),
        sent,
    )


@pytest.mark.parametrize("banked", [False, True])
def test_event_title_requests_json_with_or_without_a_store(monkeypatch, banked):
    config, sent = _model_reply(monkeypatch, {"event": "yes", "title": "Cycling race"})
    assets = race_assets()
    name = EventTitle(
        config,
        annotation_store() if banked else None,
        captions={a.id: a.llm_description for a in assets},
    )

    assert name(assets) == "Cycling race"
    assert sent[0].get("response_format") == {"type": "json_object"}
