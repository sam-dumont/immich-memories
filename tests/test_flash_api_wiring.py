"""Where films take Flash from a Flash service: the music path, the pipeline, the checks."""

from __future__ import annotations

import pytest

from immich_memories.audio.generators import ace_step_music_path as path_module
from immich_memories.audio.generators.ace_step_music_path import ladder_text, music_path_for
from immich_memories.audio.generators.factory import create_generator
from immich_memories.audio.generators.flash_api_backend import FlashApiBackend
from immich_memories.audio.music_pipeline import _ace_step_generators, create_pipeline
from immich_memories.config.loader import Config
from immich_memories.generate_music import ace_step_bundled_reason
from immich_memories.generate_music_early import music_apart_from_render
from immich_memories.preflight import CheckStatus
from immich_memories.preflight_music import check_music

SERVICE = "http://music.example.test:8002"


def _config(**ace) -> Config:
    return Config(
        ace_step={"enabled": True, "mode": "api", "flash_api_url": SERVICE, **ace},
        render={"worker_base_url": "https://worker.example.test:9000"},
    )


@pytest.fixture(autouse=True)
def no_acestep_probe(monkeypatch):
    # WHY: the ACE-Step server's /health is a network call; a Flash service URL must skip it.
    def probe(url):
        raise AssertionError("the ACE-Step server was probed")

    monkeypatch.setattr(path_module, "server_model", probe)


@pytest.mark.parametrize("variant", ["auto", "flash"])
def test_films_take_flash_from_the_service_without_asking_the_acestep_server(variant):
    path = music_path_for(_config(model_variant=variant).ace_step)

    assert path.generate and path.engine == "flash_api"
    assert ladder_text(path) == "Flash server -> bundled library"


def test_the_pipeline_asks_the_service_and_gives_it_the_key_and_the_timeout():
    config = _config(flash_api_key="k", timeout_seconds=900)

    generators, why_not = _ace_step_generators(config)

    assert why_not == ""
    [backend] = generators
    assert isinstance(backend, FlashApiBackend)
    assert backend.config.api_url == SERVICE
    assert backend.config.api_key == "k"
    assert backend.config.timeout_seconds == 900
    assert len(create_pipeline(config, separate_stems=False)._generators) == 1


def test_a_film_whose_service_is_down_still_has_the_bundled_library_behind_it():
    # The ladder ends at the bundled library: `generate_music` plays it when every
    # generator fails; the bundled-reason gate only speaks when nothing would generate.
    assert ace_step_bundled_reason(_config()) is None


def test_without_a_service_url_the_acestep_server_decides_as_before(monkeypatch):
    monkeypatch.setattr(path_module, "server_model", lambda _url: "acestep-v15-xl-turbo")
    path = music_path_for(Config(ace_step={"enabled": True, "mode": "api"}).ace_step)

    assert path.generate and path.engine == "ace_step"


def test_pinning_xl_keeps_the_acestep_server():
    path = music_path_for(_config(model_variant="xl-turbo").ace_step)

    assert path.engine == "ace_step"


def test_a_service_in_lib_mode_is_ignored():
    # WHY: lib mode runs Flash in this process; the host's own install decides.
    assert not path_module._flash_service_wanted(_config(mode="lib").ace_step)


def test_the_factory_builds_the_service_backend():
    backend = create_generator("flash_api", _config(flash_api_key="k").ace_step)

    assert isinstance(backend, FlashApiBackend)
    assert backend.name == "ACE Music V1 Flash (server)"


def test_music_starts_early_only_when_the_service_is_not_on_the_workers_host():
    assert music_apart_from_render(_config())
    on_the_worker = _config(
        flash_api_url="http://worker.example.test:8002", api_url="http://other.example.test:8000"
    )
    assert not music_apart_from_render(on_the_worker)


def test_preflight_says_a_flash_server_makes_the_music():
    row = check_music(_config())

    assert row.status is CheckStatus.OK
    assert "Flash server" in row.message
