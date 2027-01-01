"""An outing can use both the lettering Immich saw and a strictly local second reading."""

from datetime import datetime, timedelta

import pytest

from immich_memories.analysis.events.picture_signs import local_reader, read_banners
from immich_memories.analysis.events.signs import SignPicture, words_by_picture
from immich_memories.config import Config
from immich_memories.tracks.events import EventShot


def photos(n):
    return tuple(
        SignPicture(
            str(i),
            datetime(2032, 4, 5) + timedelta(minutes=i),
            ("OAKFORD",),
            captioned=True,
            shows=EventShot.START if i == n - 1 else EventShot.COURSE,
        )
        for i in range(n)
    )


def test_one_banner_is_still_one_picture_when_both_readers_see_it():
    asked = []

    def read(key):
        asked.append(key)
        return ("OAKFORD", "RIDGE CLASSIC")

    signs = read_banners(photos(26), read)
    assert len(asked) == len(set(asked)) == 14
    assert "25" in asked
    assert len(signs) == 26
    assert signs[-1].lines == ("OAKFORD", "RIDGE CLASSIC")
    assert words_by_picture(signs)["25"] == {"oakford", "ridge", "classic"}


def test_only_read_detected_events_and_do_not_lose_immich_when_the_model_fails():
    plain = (SignPicture("x", datetime(2031, 3, 5), ("BANK",)),)
    assert read_banners(plain, lambda _: pytest.fail("ordinary day")) == plain

    def unavailable(key):
        raise TimeoutError

    assert read_banners(photos(3), unavailable) == photos(3)


@pytest.mark.parametrize(
    "base",
    [
        "https://model.example",
        "http://192.168.1.1",
        "http://localhost.example",
        "http://127.0.0.1@outside.example",
    ],
)
def test_a_nonlocal_model_is_never_given_a_sign(base):
    cfg = Config()
    cfg.title_screens.llm_titles = True
    cfg.llm = cfg.llm.model_copy(
        update={
            "enabled": True,
            "model": "reader",
            "provider": "openai-compatible",
            "base_url": base,
        }
    )
    assert local_reader(cfg) is None


def test_a_preview_never_needs_fetching_and_the_model_only_transcribes(tmp_path, monkeypatch):
    from immich_memories.cache.thumbnail_cache import ThumbnailCache

    cfg = Config()
    cfg.llm = cfg.llm.model_copy(
        update={
            "enabled": True,
            "model": "reader",
            "provider": "openai-compatible",
            "base_url": "http://127.0.0.1:8082/v1",
        }
    )
    assert local_reader(cfg) is None
    cfg.title_screens.llm_titles = True
    cache = ThumbnailCache(tmp_path)
    cache.put("held", "preview", b"picture")

    async def local(prompt, **kw):
        assert kw["images"] == (b"picture",)
        assert "held" not in prompt
        return '["NORTHBANK","CUP","2031"]'

    # WHY: no local model is required by the unit suite.
    monkeypatch.setattr("immich_memories.analysis.events.picture_signs.query_llm", local)
    read = local_reader(cfg, cache=cache)
    assert read and read("missing") == ()
    assert read("held") == ("NORTHBANK", "CUP", "2031")


def test_a_film_combines_two_readings_and_remembers_the_result(tmp_path, monkeypatch):
    from immich_memories.db import open_store
    from tests.store.test_event_names import banners, captioned, race, title

    cfg = Config()
    cfg.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    cfg.title_screens.llm_titles = True
    cfg.llm = cfg.llm.model_copy(
        update={
            "enabled": True,
            "model": "reader",
            "provider": "openai-compatible",
            "base_url": "http://127.0.0.1:8082/v1",
        }
    )
    store = open_store(cfg)
    captioned(store, "Runners at the finish line", "race-00", "race-04", "race-08")
    immich = banners("race-00", "race-04", said="OAKFORD TRAIL 2024")
    calls = []

    def read(key):
        calls.append(key)
        return ("OAKFORD TRAIL 2024",) if key == "race-08" else ()

    # WHY: test the combined decision without a vision server.
    monkeypatch.setattr(
        "immich_memories.analysis.events.picture_signs.local_reader", lambda _config: read
    )
    assert title(store, cfg, immich, race()) == "Oakford Trail · 2024"
    assert "race-08" in calls
    before = len(calls)
    assert title(store, cfg, immich, race()) == "Oakford Trail · 2024"
    assert len(calls) == before


def test_a_day_subtitle_made_of_filler_and_people_is_not_evidence():
    from immich_memories.titles.film_stories import FilmStories, FilmStory
    from immich_memories.titles.film_subtitle import checked_day_lines

    stories = FilmStories(stories=(FilmStory("The outing", "major", people=("Kit Example",)),))
    assert checked_day_lines(
        "Oakford", "A day at home with Kit", params={}, stories=stories, people=[], locale="en"
    ) == ("Oakford", None)


def test_disabling_model_titles_skips_the_picture_model_for_this_film(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from immich_memories.analysis.events.film import event_reader
    from immich_memories.db import open_store
    from tests.store.test_event_names import banners, captioned, race

    cfg = Config()
    cfg.database.url = f"sqlite:///{tmp_path / 'store.db'}"
    cfg.title_screens.llm_titles = True
    store = open_store(cfg)
    captioned(store, "Runners at the finish line", "race-00", "race-04", "race-08")
    immich = banners("race-00", "race-04", said="OAKFORD TRAIL 2024")
    calls = []
    # WHY: no actual model is consulted.
    monkeypatch.setattr(
        "immich_memories.analysis.events.picture_signs.local_reader",
        lambda cfg: calls.append(cfg.title_screens.llm_titles),
    )
    reader = event_reader(
        [SimpleNamespace(asset=p) for p in race()], [], cfg, immich, False, model_titles=False
    )
    assert reader and reader() == "Oakford Trail · 2024"
    assert not any(calls)
    assert cfg.title_screens.llm_titles
