"""Native worker capability contract, independent of the HTTP lifecycle."""

from uuid import uuid4

from conftest import render_request_body


def test_a_cpu_only_host_still_renders_and_says_the_card_is_missing():
    """Measured 2026-09-14: NVENC 219 s against libx264 258 s on the same node.

    The card is worth about 15% of the render, so refusing without it turns a
    slower film into no film.
    """
    from immich_memories_render_worker.native import NativeRenderer

    # WHY: replace the machine capability boundary; CI has no NVIDIA device.
    health = NativeRenderer(capabilities=lambda: {"titles": "CPU", "encoders": []}).health()
    assert health["ready"] is True
    assert health["accelerated"] is False


def test_a_cuda_host_reports_itself_accelerated():
    from immich_memories_render_worker.native import NativeRenderer

    # WHY: replace the machine capability boundary; CI has no NVIDIA device.
    health = NativeRenderer(
        capabilities=lambda: {"titles": "CUDA", "encoders": ["h264_nvenc"]}
    ).health()
    assert health["accelerated"] is True


def test_missing_capabilities_are_named_one_by_one():
    from immich_memories_render_worker.native import _capability_degradations

    assert (
        _capability_degradations({"titles": "CUDA", "encoders": ["h264_nvenc"]}, "h264_nvenc") == []
    )
    reported = _capability_degradations({"titles": "CPU", "encoders": []}, "h264_nvenc")
    assert reported == [
        "title screens rendered on CPU",
        "h264_nvenc is not available on this host",
    ]


def test_a_film_that_lost_shots_to_an_outage_is_refused_with_the_reason(monkeypatch, tmp_path):
    from types import SimpleNamespace

    import pytest
    from immich_memories_render_worker import access, native_plan
    from immich_memories_render_worker.models import RenderRequest
    from immich_memories_render_worker.native import NativeRenderer

    from immich_memories import generate
    from immich_memories.api.sync_client import SyncImmichClient
    from immich_memories.config.loader import Config
    from immich_memories.generate_lost_shots import LostShots

    waited = []

    def look_up(_request, _directory, client, _progress, **_kwargs):
        client.outage_watch.announce(3, 15)
        return SimpleNamespace(config=Config())

    # WHY: Immich and the renderer are the boundaries; what the worker says of them is tested.
    monkeypatch.setattr(access, "render_client", lambda _r: SyncImmichClient("http://i.test", "k"))
    monkeypatch.setattr(native_plan, "generation_params", look_up)
    monkeypatch.setattr(
        generate,
        "generate_memory",
        lambda *_a, **_k: SimpleNamespace(
            assembly_clips=(), drawn_effects=None, lost_shots=LostShots(1, 1)
        ),
    )
    request = RenderRequest.model_validate(
        render_request_body(
            clips=[{"asset_id": str(uuid4()), "start": 0, "end": 3, "render_mode": "motion"}],
            url="http://i.test",
            api_key="k",
        )
    )
    renderer = NativeRenderer(capabilities=lambda: {"titles": "CPU", "encoders": []})

    with pytest.raises(RuntimeError, match="1 of 1 shots are missing .* Immich stopped answering"):
        renderer.render(request, tmp_path, lambda *event: waited.append(event))

    assert waited == [("download", 0.0, "stage.immich.waiting?waited=3&limit=15")]
