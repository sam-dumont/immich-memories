"""The WordNet corpus has a second source for a busy host: same commit, same SHA-256."""

from __future__ import annotations

from unittest.mock import patch

from click.testing import CliRunner

from immich_memories.cli import main
from immich_memories.config.loader import Config
from immich_memories.config.models.free_text import WORDNET_MIRROR_URL, WORDNET_URL
from immich_memories.model_acquisition import acquisition_plan
from immich_memories.pinned_models import WORDNET


def _wordnet_item(config: Config):
    return next(item for item in acquisition_plan(config) if item.artifact == WORDNET)


def test_the_default_wordnet_url_comes_with_a_mirror_of_the_same_commit_and_file():
    item = _wordnet_item(Config())

    assert item.url == WORDNET_URL
    assert item.mirror == WORDNET_MIRROR_URL
    commit = WORDNET_URL.split("/nltk_data/")[1].split("/")[0]
    assert (
        f"https://cdn.jsdelivr.net/gh/nltk/nltk_data@{commit}/packages/corpora/wordnet.zip"
    ) == WORDNET_MIRROR_URL


def test_a_wordnet_url_the_user_set_gets_no_mirror():
    item = _wordnet_item(Config(free_text={"wordnet_url": "http://mine.example/wordnet.zip"}))

    assert item.mirror is None


def test_models_fetch_hands_the_mirror_to_the_download(tmp_path):
    config = Config(free_text={"wordnet": str(tmp_path / "wordnet.zip")})
    calls: dict[str, str | None] = {}

    def record(*, url, destination, sha256, mirror=None, **_rest):
        calls[url] = mirror
        return "downloaded"

    config_path = tmp_path / "c.yaml"
    config_path.write_text("immich:\n  url: http://immich\n  api_key: k\n")
    with (
        # WHY: the command is under test, not the network; the digest and mirror are what is checked.
        patch("immich_memories.cli.models_cmd.fetch_pinned_model", side_effect=record),
        patch("immich_memories.cli.models_cmd.install_music_v5", return_value="downloaded"),
        patch("immich_memories.cli.models_cmd.acquisition_plan") as plan,
    ):
        plan.return_value = [item for item in acquisition_plan(config) if item.artifact == WORDNET]
        result = CliRunner().invoke(
            main, ["-c", str(config_path), "models", "fetch", "--no-detectors"]
        )

    assert result.exit_code == 0, result.output
    assert calls == {WORDNET_URL: WORDNET_MIRROR_URL}
