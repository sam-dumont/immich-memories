"""Music reads the finished cut, without reopening any pictures."""

import json
from unittest.mock import patch

import httpx
import pytest

from immich_memories.config.loader import Config
from immich_memories.config.models.llm import LLMConfig
from tests.annotation_rows import add_rows, annotation_store


@pytest.mark.asyncio
@pytest.mark.parametrize("tier", ["basic", "gpu"])
async def test_music_uses_the_local_mood_without_a_configured_llm(tmp_path, tier):
    from immich_memories.audio.text_mood import mood_for_cut

    config = Config(tier=tier)
    config.cache.directory = str(tmp_path / "cache")
    (tmp_path / "plan.private.json").write_text(json.dumps({"story": {"thesis": "A fair"}}))
    # WHY: without a configured model, the HTTP boundary must stay unused.
    with patch("httpx.AsyncClient.post", side_effect=AssertionError("Unexpected LLM call")) as post:
        choice = await mood_for_cut(config, tmp_path, ())

    post.assert_not_called()
    assert choice.source == "rules_no_model"
    assert choice.mood.primary_mood == "playful"


@pytest.mark.asyncio
@pytest.mark.parametrize("tier", ["basic", "gpu", "full"])
async def test_cut_text_answers_once_and_is_reused_without_images(tmp_path, tier):
    from immich_memories.audio.text_mood import mood_for_cut

    config = Config(
        tier=tier,
        llm={
            "enabled": True,
            "base_url": "http://localhost:11434",
            "model": "text-reader",
            "provider": "ollama",
        },
    )
    config.cache.directory = str(tmp_path / "cache")
    config.cache.cache_path.mkdir()

    add_rows(
        annotation_store(),
        "descriptions",
        {
            "asset_id": "kept",
            "model": config.editorial.description_model,
            "text": "Laughing on a carousel",
            "source": "model",
        },
        {"asset_id": "kept", "model": "old-producer", "text": "Old description", "source": "model"},
        {
            "asset_id": "dropped",
            "model": config.editorial.description_model,
            "text": "A dropped picture",
            "source": "model",
        },
    )
    attempt = tmp_path / "attempt"
    attempt.mkdir()
    (attempt / "plan.private.json").write_text(
        json.dumps(
            {
                "story": {
                    "thesis": "A noisy afternoon at the fair",
                    "episodes": [
                        {"episode": "fair", "title": "The carousel"},
                    ],
                },
                "carriers": [
                    {
                        "asset_id": "kept",
                        "story_episode": "fair",
                        "depicted_moment": "moment-001",
                        "seconds": 4,
                    }
                ],
            }
        )
    )
    response = httpx.Response(
        200,
        request=httpx.Request("POST", "http://localhost"),
        json={
            "response": '{"primary_mood":"playful","energy_level":"high",'
            '"tempo_suggestion":"fast","genre_suggestions":["pop"],"specific_style":null}',
            "done": True,
        },
    )
    # WHY: intercept only the external model's HTTP boundary; the bank is real SQLite.
    with patch("httpx.AsyncClient.post", return_value=response) as post:
        first = await mood_for_cut(config, attempt, ("kept",))
        second = await mood_for_cut(config, attempt, ("kept",))

    assert first == second
    assert first.mood.primary_mood == "playful"
    assert first.source == "cut_text"
    assert post.call_count == 1
    payload = post.call_args.kwargs["json"]
    assert "images" not in payload
    shape = payload["format"]
    assert shape["properties"]["genre_suggestions"]["items"]["enum"]
    assert "relaxings" not in shape["properties"]["genre_suggestions"]["items"]["enum"]
    assert shape["properties"]["primary_mood"]["enum"]
    assert "A noisy afternoon at the fair" in payload["prompt"]
    assert "The carousel" in payload["prompt"]
    assert "Laughing on a carousel" in payload["prompt"]
    assert "Old description" not in payload["prompt"]
    assert "A dropped picture" not in payload["prompt"]
    assert "moment-001" not in payload["prompt"]


def test_bundled_selection_uses_the_cut_mood_and_leaves_clip_facts_alone(tmp_path):
    from immich_memories.generate_music import resolve_music
    from immich_memories.processing.assembly_config import AssemblyClip

    config = Config(
        tier="full",
        llm={
            "enabled": True,
            "base_url": "http://localhost:11434",
            "model": "text-reader",
            "provider": "ollama",
        },
    )
    config.cache.directory = str(tmp_path / "cache")
    config.ace_step.enabled = config.musicgen.enabled = False
    attempt = tmp_path / "attempt"
    attempt.mkdir()
    (attempt / "plan.private.json").write_text(
        json.dumps(
            {
                "story": {"thesis": "An afternoon on the carousel"},
                "carriers": [{"asset_id": "kept", "seconds": 4}],
            }
        )
    )
    library = tmp_path / "library"
    (library / "happy").mkdir(parents=True)
    (library / "happy" / "fair.opus").touch()
    (library / "sad").mkdir()
    (library / "sad" / "sad.opus").touch()
    clip = AssemblyClip(
        path=tmp_path / "unopened.jpg", asset_id="kept", duration=4, llm_emotion="sad"
    )
    response = httpx.Response(
        200,
        request=httpx.Request("POST", "http://localhost"),
        json={
            "response": '{"primary_mood":"playful","energy_level":"high",'
            '"tempo_suggestion":"fast","genre_suggestions":["pop"],"specific_style":null}',
            "done": True,
        },
    )
    # WHY: the HTTP model and FFmpeg mastering are external services; selection runs for real.
    with (
        patch("httpx.AsyncClient.post", return_value=response),
        patch(
            "immich_memories.audio.mastering.master_music_track", side_effect=lambda src, _dest: src
        ),
    ):
        selected = resolve_music(
            config,
            None,
            False,
            [clip],
            tmp_path / "output",
            None,
            bundled_library=library,
            transition_overlap=0,
            editorial_attempt_dir=attempt,
        )
    assert selected.path == library / "happy" / "fair.opus"
    assert clip.llm_emotion == "sad"
    record = json.loads((attempt / "music-mood.private.json").read_text())
    assert record["source"] == "cut_text"
    assert record["mood"]["primary_mood"] == "playful"


@pytest.mark.asyncio
async def test_standalone_mixer_does_not_contact_a_vision_model_by_default(tmp_path):
    from immich_memories.audio.mixer_class import AudioMixer

    video = tmp_path / "input.mp4"
    video.write_bytes(b"original film")
    output = tmp_path / "output.mp4"
    # WHY: FFprobe and HTTP are external boundaries; an empty music directory needs no encoder.
    with (
        patch("immich_memories.audio.mixer.get_video_duration", return_value=10),
        patch("subprocess.run", side_effect=AssertionError("No implicit frame extraction")),
        patch("httpx.AsyncClient.post", side_effect=AssertionError("No implicit vision request")),
    ):
        await AudioMixer(cache_dir=tmp_path / "music").add_music_to_video(video, output)
    assert output.read_bytes() == video.read_bytes()


@pytest.mark.asyncio
async def test_an_invalid_mood_is_not_banked_or_retried_with_pictures(tmp_path):
    from immich_memories.audio.text_mood import mood_for_cut

    config = Config(
        tier="full",
        llm=LLMConfig(
            enabled=True, base_url="http://localhost:11434", provider="ollama", model="reader"
        ),
    )
    config.cache.directory = str(tmp_path / "cache")
    (tmp_path / "plan.private.json").write_text(json.dumps({"story": {"thesis": "A fair"}}))
    answers = [
        {
            "primary_mood": "invented",
            "energy_level": "high",
            "tempo_suggestion": "fast",
            "genre_suggestions": ["pop"],
            "specific_style": None,
        },
        {
            "primary_mood": "playful",
            "energy_level": "high",
            "tempo_suggestion": "fast",
            "genre_suggestions": ["pop"],
            "specific_style": None,
        },
    ]
    replies = [
        httpx.Response(
            200,
            request=httpx.Request("POST", "http://localhost"),
            json={"response": json.dumps(answer), "done": True},
        )
        for answer in answers
    ]
    # WHY: the model first returns a syntactically valid but unsupported mood.
    with patch("httpx.AsyncClient.post", side_effect=replies) as post:
        failed = await mood_for_cut(config, tmp_path, ())
        recovered = await mood_for_cut(config, tmp_path, ())
        assert all("images" not in call.kwargs["json"] for call in post.call_args_list)
    assert failed.source == "rules_text_unavailable"
    assert recovered.source == "cut_text"
    assert recovered.mood.primary_mood == "playful"


@pytest.mark.parametrize(
    ("flash", "asked", "not_asked"),
    [(True, "genre_families", "genre_suggestions"), (False, "genre_suggestions", "genre_families")],
)
@pytest.mark.asyncio
async def test_only_flash_asks_the_model_for_genre_families(tmp_path, flash, asked, not_asked):
    from immich_memories.audio.text_mood import mood_for_cut

    config = Config(
        tier="full",
        llm=LLMConfig(
            enabled=True, base_url="http://localhost:11434", provider="ollama", model="reader"
        ),
    )
    config.cache.directory = str(tmp_path / "cache")
    if flash:
        config.ace_step.enabled = True
        config.ace_step.mode = "api"
        config.ace_step.flash_api_url = "http://localhost:8002"
    (tmp_path / "plan.private.json").write_text(json.dumps({"story": {"thesis": "A fair"}}))
    answer = {"primary_mood": "happy", "energy_level": "high", "tempo_suggestion": "fast"}
    answer |= {asked: ["rock"], "specific_style": None}
    reply = httpx.Response(
        200,
        request=httpx.Request("POST", "http://localhost"),
        json={"response": json.dumps(answer), "done": True},
    )
    # WHY: the text model is an external service.
    with patch("httpx.AsyncClient.post", return_value=reply) as post:
        choice = await mood_for_cut(config, tmp_path, ())

    sent = json.dumps(post.call_args.kwargs["json"])
    assert asked in sent and not_asked not in sent
    assert ("best match first" in sent) is flash
    assert choice.source == "cut_text"
    assert getattr(choice.mood, asked) == ["rock"]
