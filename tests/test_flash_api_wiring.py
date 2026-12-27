"""Where films take Flash from a Flash service: the music path, the pipeline, the checks."""

from __future__ import annotations

import socket

import pytest

from immich_memories.audio.generators import ace_step_music_path as path_module
from immich_memories.audio.generators.ace_step_music_path import ladder_text, music_path_for
from immich_memories.audio.generators.factory import create_generator
from immich_memories.audio.generators.flash_api_backend import FlashApiBackend
from immich_memories.audio.generators.flash_service import FlashService
from immich_memories.audio.music_pipeline import _ace_step_generators, create_pipeline
from immich_memories.config.loader import Config
from immich_memories.generate_music import ace_step_bundled_reason
from immich_memories.preflight import CheckStatus
from immich_memories.preflight_music import check_music
from tests.flash_service_fakes import StubWorker, serving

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


KEY = "s3cret-token"


def _row(tmp_path, health=None, *, key=KEY, ready=True):
    service = FlashService(StubWorker(), token=KEY, ready=lambda: ready, workdir=tmp_path)
    if health is not None:
        service.health = lambda: health  # type: ignore[method-assign]
    with serving(service) as url:
        return check_music(_config(flash_api_url=url, flash_api_key=key))


def test_preflight_asks_the_flash_server_and_says_it_makes_the_music(tmp_path):
    row = _row(tmp_path)

    assert row.status is CheckStatus.OK
    assert "Flash server" in row.message


@pytest.mark.parametrize("key", ["", "wrong"])
def test_preflight_names_a_key_the_service_refuses(tmp_path, key):
    row = _row(tmp_path, key=key)

    assert row.status is CheckStatus.WARNING
    assert "refused the key" in row.message and "flash_api_key" in row.message
    assert KEY not in row.message + (row.details or "")


def test_preflight_says_what_an_older_service_misses_and_how_to_update_it(tmp_path):
    row = _row(tmp_path, {"status": "ok", "busy": False, "any_length": True})

    assert row.status is CheckStatus.WARNING
    assert "isn't shaped to the film" in row.details and "Update" in row.details


def test_preflight_tells_a_silent_server_from_one_without_flash(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        silent = check_music(_config(flash_api_url=f"http://127.0.0.1:{sock.getsockname()[1]}"))

    assert silent.status is CheckStatus.WARNING and "does not answer" in silent.message
    assert "not installed there" in _row(tmp_path, ready=False).message
